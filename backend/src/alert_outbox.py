"""Durable alert delivery for the existing standard SNS email topic."""
import logging
import os

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, EndpointConnectionError

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)
MAX_ATTEMPTS = 5
RETRYABLE = {"InternalError", "InternalFailure", "ServiceUnavailable", "ServiceUnavailableException",
             "Throttling", "ThrottlingException", "TooManyRequestsException", "KMSThrottling",
             "RequestLimitExceeded", "ExpiredToken", "ExpiredTokenException"}


def enqueue(trips, trip_put, alert, t):
    """Commit the version-checked trip write and immutable message together."""
    item = {**alert, "status": "PENDING", "attempts": 0, "queue": "open", "dueAt": t,
            "expiresAt": t + 7 * 86400}
    trips.meta.client.transact_write_items(TransactItems=[
        {"Put": {"TableName": trips.name, **trip_put}},
        {"Put": {"TableName": os.environ["ALERT_OUTBOX_TABLE"], "Item": item,
                 "ConditionExpression": "attribute_not_exists(eventId)"}},
    ])


def transition(outbox, event, status, due=None, **fields):
    # Fence stale workers, including a delayed retry from an earlier attempt.
    item = {**event, **fields, "status": status}
    if due is None:
        item.pop("queue")
        item.pop("dueAt")
    else:
        item["dueAt"] = due
    try:
        outbox.put_item(Item=item, ConditionExpression="#s = :old AND attempts = :n",
                        ExpressionAttributeNames={"#s": "status"},
                        ExpressionAttributeValues={":old": event["status"], ":n": event["attempts"]})
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return
        raise
    if status in {"FAILED", "UNKNOWN", "PENDING"}:
        LOG.warning("Alert delivery status=%s attempt=%d", status, item["attempts"])
    elif status == "DELIVERED":
        LOG.info("Alert delivery status=DELIVERED attempt=%d", item["attempts"])
    return item


def acknowledge(outbox, event):
    # SNS acceptance is durable before touching cooldown history. Repeating this
    # step after a write failure cannot publish or overwrite a reset/new alert.
    try:
        outbox.meta.client.update_item(
            TableName=os.environ["TRIPS_TABLE"], Key={"tripId": event["tripId"]},
            ConditionExpression="pendingAlert.eventId = :id",
            UpdateExpression=("SET lastAlertId = :id, lastAlertEpoch = :t, lastAlertState = :s, "
                              "#v = #v + :one REMOVE pendingAlert"),
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":id": event["eventId"], ":t": event["acceptedAt"],
                                       ":s": event["state"], ":one": 1})
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    transition(outbox, event, "DELIVERED")


def claim(outbox, event, t):
    # The watchdog outlives both publishing Lambdas. An abandoned in-flight
    # send cannot be retried blindly on an SNS standard topic.
    sending = {**event, "status": "SENDING", "attempts": event["attempts"] + 1, "dueAt": t + 60}
    try:
        outbox.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": {
                "TableName": os.environ["TRIPS_TABLE"], "Key": {"tripId": event["tripId"]},
                "ConditionExpression": "pendingAlert.eventId = :id AND expiresAt > :t",
                "ExpressionAttributeValues": {":id": event["eventId"], ":t": t}}},
            {"Put": {"TableName": outbox.name, "Item": sending,
                     "ConditionExpression": "#s = :ready AND attempts = :n AND dueAt <= :t",
                     "ExpressionAttributeNames": {"#s": "status"},
                     "ExpressionAttributeValues": {":ready": "PENDING", ":n": event["attempts"], ":t": t}}},
        ])
    except ClientError as exc:
        reasons = exc.response.get("CancellationReasons", [])
        if not reasons or exc.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        if reasons[0].get("Code") == "ConditionalCheckFailed":
            transition(outbox, event, "CANCELLED")
        elif not any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
            raise
        return
    return sending


def deliver(outbox, event_id, t):
    event = outbox.get_item(Key={"eventId": event_id}, ConsistentRead=True).get("Item")
    if not event or "dueAt" not in event or event["dueAt"] > t:
        return
    if event["status"] == "ACCEPTED":
        return acknowledge(outbox, event)
    if event["status"] == "SENDING":
        transition(outbox, event, "UNKNOWN")
        return
    # Disable automatic transport retries. A lost response might hide a
    # successful publish, so only retry connection failures and SNS rejections.
    sns = boto3.client("sns", config=Config(connect_timeout=2, read_timeout=5,
                                            retries={"total_max_attempts": 1}))
    sending = claim(outbox, event, t)
    if not sending:
        return
    try:
        response = sns.publish(
            TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=event["subject"], Message=event["message"],
            MessageAttributes={"tripId": {"DataType": "String", "StringValue": event["tripId"]}})
    except ClientError as exc:
        retry = exc.response["Error"]["Code"] in RETRYABLE
    except (EndpointConnectionError, ConnectTimeoutError):
        retry = True
    except BotoCoreError:
        transition(outbox, sending, "UNKNOWN")
        return
    else:
        if not response.get("MessageId"):
            transition(outbox, sending, "UNKNOWN")
            return
        accepted = transition(outbox, sending, "ACCEPTED", due=t, acceptedAt=t)
        if accepted:
            acknowledge(outbox, accepted)
        return
    attempts = int(sending["attempts"])
    if retry and attempts < MAX_ATTEMPTS:
        transition(outbox, sending, "PENDING", due=t + 60 * 2 ** (attempts - 1))
    else:
        transition(outbox, sending, "FAILED")


def try_delivery(outbox, event_id, t):
    try:
        deliver(outbox, event_id, t)
    except (BotoCoreError, ClientError):
        # Never ask a rider to repeat an already committed simulator write.
        # The durable state determines the next safe action on the next tick.
        LOG.error("Alert delivery storage or client failure")


def drain(outbox, t):
    params = {"IndexName": "DueAlerts",
              "KeyConditionExpression": Key("queue").eq("open") & Key("dueAt").lte(t)}
    while True:
        try:
            page = outbox.query(**params)
        except (BotoCoreError, ClientError):
            # Keep trip evaluation running. Due entries remain indexed for the next tick.
            LOG.error("Alert delivery index query failed")
            return
        for item in page["Items"]:
            try_delivery(outbox, item["eventId"], t)
        if "LastEvaluatedKey" not in page:
            return
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]

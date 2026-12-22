"""Check the SAM monitoring contract against the metrics produced in Lambda."""
import json
from pathlib import Path

import pytest
import yaml

import alert_outbox


class SamLoader(yaml.SafeLoader):
    """Preserve CloudFormation intrinsics so references can be checked without AWS."""


def intrinsic(loader, tag, node):
    if isinstance(node, yaml.SequenceNode):
        return {tag: loader.construct_sequence(node)}
    return {tag: loader.construct_scalar(node)}


SamLoader.add_multi_constructor("!", intrinsic)
template = yaml.load((Path(__file__).parents[1] / "template.yaml").read_text(encoding="utf-8"), Loader=SamLoader)
parameters = template["Parameters"]
resources = template["Resources"]


def properties(kind):
    return {key: resource["Properties"] for key, resource in resources.items() if resource["Type"] == kind}


alarms = properties("AWS::CloudWatch::Alarm")
functions = properties("AWS::Serverless::Function")


def test_log_retention_and_opt_in_defaults():
    assert parameters["RequireUniqueIdentity"]["Default"] == "false"
    assert parameters["EnableEmailAlerts"]["Default"] == "false"
    retention = parameters["LogRetentionDays"]
    assert retention["Default"] == 7 and 7 in retention["AllowedValues"]
    logs = properties("AWS::Logs::LogGroup").values()
    assert all(log["RetentionInDays"] == {"Ref": "LogRetentionDays"} for log in logs)
    assert {log["LogGroupName"]["Sub"] for log in logs} == {
        "/aws/lambda/${" + name + "}" for name in functions}


def test_alarm_thresholds_are_configurable_and_no_rider_notifications():
    for alarm in alarms.values():
        threshold = parameters[alarm["Threshold"]["Ref"]]
        assert threshold["Type"] == "Number" and threshold["MinValue"] >= 1
        assert alarm["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
        assert alarm["Period"] == 300 and alarm["EvaluationPeriods"] == 1
        assert not alarm.get("AlarmActions")
        if alarm["MetricName"] != "PendingOverdueSeconds":
            assert alarm["Statistic"] == "Sum"
            assert alarm["TreatMissingData"] == "notBreaching"
            assert threshold["Default"] == 1


def test_api_alarm_matches_rest_api_name_and_stage():
    api = resources["FogApi"]["Properties"]
    alarm = alarms["ApiServerErrors"]
    assert (alarm["Namespace"], alarm["MetricName"]) == ("AWS/ApiGateway", "5XXError")
    assert alarm["Threshold"] == {"Ref": "Api5xxThreshold"}
    assert {d["Name"]: d["Value"] for d in alarm["Dimensions"]} == {
        "ApiName": api["Name"], "Stage": api["StageName"]}


@pytest.mark.parametrize("metric,targets", [
    ("Errors", {"EvaluateFunction", "PollerFunction", "CreateTripFunction"}),
    ("Throttles", set(functions)),
])
def test_lambda_alarms_are_scoped_to_functions(metric, targets):
    matched = [a for a in alarms.values() if a["Namespace"] == "AWS/Lambda" and a["MetricName"] == metric]
    assert {a["Dimensions"][0]["Value"]["Ref"] for a in matched} == targets
    for alarm in matched:
        assert len(alarm["Dimensions"]) == 1 and alarm["Dimensions"][0]["Name"] == "FunctionName"
        assert alarm["Threshold"] == {"Ref": f"Lambda{metric}Threshold"}


def test_alarm_namespace_dimensions_and_missing_poll_policy(monkeypatch, capsys):
    for function in ("PollerFunction", "EvaluateFunction"):
        binding = functions[function]["Environment"]["Variables"]["ALERT_OUTBOX_TABLE"]
        assert binding == {"If": ["EmailEnabled", {"Ref": "AlertOutbox"}, {"Ref": "AWS::NoValue"}]}
    custom = {a["MetricName"]: a for a in alarms.values() if a["Namespace"] == "FogMode/Alerts"}
    assert set(custom) == {"AlertsUnknown", "AlertsFailed", "PendingOverdueSeconds"}
    monkeypatch.setenv("ALERT_OUTBOX_TABLE", "test-table")
    for name, alarm in custom.items():
        alert_outbox.emit_metric(name, 1, "Seconds" if name == "PendingOverdueSeconds" else "Count")
        data = json.loads(capsys.readouterr().out)
        definition, = data["_aws"]["CloudWatchMetrics"]
        assert data["_aws"]["Timestamp"] > 0
        assert definition["Namespace"] == alarm["Namespace"]
        assert definition["Dimensions"] == [["OutboxTable"]]
        assert data["OutboxTable"] == "test-table"
        assert alarm["Dimensions"] == [{"Name": "OutboxTable", "Value": {"Ref": "AlertOutbox"}}]
        assert alarm["Threshold"] == {"Ref": name + "Threshold"}
    pending = custom["PendingOverdueSeconds"]
    assert pending["Statistic"] == "Maximum"
    assert parameters["PendingOverdueSecondsThreshold"]["Default"] == 300
    assert pending["TreatMissingData"] == {"If": ["MonitorAlertPolling", "breaching", "notBreaching"]}
    assert template["Conditions"]["MonitorAlertPolling"] == {
        "And": [{"Condition": "EmailEnabled"}, {"Equals": [{"Ref": "SchedulerState"}, "ENABLED"]}]}

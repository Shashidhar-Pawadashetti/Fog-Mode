"""Read-only Fog Mode release inventory. Never dump raw AWS responses."""
import argparse
from datetime import datetime, timezone
import json
import logging
import re
import sys

import boto3

ROUTES = {"/create-trip", "/trip-state/{tripId}", "/planner/trains", "/sim/{action}",
          "/sim/delay", "/sim/freeze", "/sim/reset"}
AUTH = {"AWS_IAM", "NONE", "CUSTOM", "COGNITO_USER_POOLS"}
CHOICES = {
    "RequireUniqueIdentity": {"true", "false"},
    "EnableEmailAlerts": {"true", "false"},
    "ReservePollerConcurrency": {"true", "false"},
    "SchedulerState": {"ENABLED", "DISABLED"},
    "FeedMode": {"simulated", "hybrid", "live"},
}
NUMBERS = {"AlertCooldownSeconds", "RailRadarMonthlyLimit", "RailRadarDailyLimit", "RailRadarMinuteLimit",
           "LogRetentionDays", "PendingOverdueSecondsThreshold", "AlertsUnknownThreshold", "AlertsFailedThreshold",
           "LambdaErrorsThreshold", "LambdaThrottlesThreshold", "Api5xxThreshold"}


def safe_parameters(parameters):
    result = {}
    for parameter in parameters:
        key, value = parameter["ParameterKey"], parameter.get("ParameterValue", "")
        if value in CHOICES.get(key, ()):
            result[key] = value
        elif key in NUMBERS and re.fullmatch(r"[0-9]{1,9}", value):
            result[key] = value
        elif key == "RailRadarBillingPeriod" and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
            result[key] = value
    return result


def inventory(cf, gateway, stack_name, prefix):
    stack = cf.describe_stacks(StackName=stack_name)["Stacks"][0]
    api_id = cf.describe_stack_resource(StackName=stack_name, LogicalResourceId="FogApi")[
        "StackResourceDetail"]["PhysicalResourceId"]
    stage = gateway.get_stage(restApiId=api_id, stageName="dev")
    deployment = stage["deploymentId"]
    if stage.get("canarySettings", {}).get("percentTraffic") or not re.fullmatch("[a-z0-9]{1,20}", deployment):
        raise ValueError("Unexpected stage configuration")
    summary = gateway.get_deployment(restApiId=api_id, deploymentId=deployment, embed=["apisummary"])["apiSummary"]
    routes = []
    for path, methods in sorted(summary.items()):
        for method, config in sorted(methods.items()):
            if path not in ROUTES or method not in {"GET", "POST", "OPTIONS", "ANY"}:
                raise ValueError("Unreviewed route")
            auth = config["authorizationType"]
            if auth not in AUTH:
                raise ValueError("Unreviewed authorizer")
            routes.append({"method": method, "stagePath": "/dev" + path,
                           "expectedPublicPath": prefix.rstrip("/") + path,
                           "authorization": auth, "apiKeyRequired": bool(config.get("apiKeyRequired"))})
    if not routes:
        raise ValueError("Empty deployment")
    parameters = stack.get("Parameters", [])
    safe = safe_parameters(parameters)
    return {"capturedUtc": datetime.now(timezone.utc).isoformat(),
            "operatorConfirmed": {"publicAuth": "HTTP Basic", "apiPrefix": prefix,
                                  "staticPaths": ["/", "/favicon.svg", "/assets/*", "/data/*"]},
            "stageDeployment": deployment, "routes": routes, "stackParameters": safe,
            "omittedParameterCount": len(parameters) - len(safe)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--public-prefix", choices=["/", "/api"], required=True)
    parser.add_argument("--confirm-basic-and-static-paths", required=True, action="store_true")
    args = parser.parse_args()
    # Keep SDK diagnostics, API payloads and exception details out of the export.
    logging.disable(logging.CRITICAL)
    try:
        session = boto3.Session(region_name=args.region)
        report = inventory(session.client("cloudformation"), session.client("apigateway"),
                           args.stack, args.public_prefix)
    except Exception:
        print("Export stopped. Check read access, stack, stage, routes and authorization types.", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

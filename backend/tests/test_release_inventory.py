from pathlib import Path
import json
from unittest.mock import Mock
import pytest


def test_release_snapshot_only_includes_safe_deployed_fields(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    from export_release import inventory
    cf, gateway = Mock(), Mock()
    cf.describe_stacks.return_value = {"Stacks": [{"Outputs": ["private"], "Parameters": [
        {"ParameterKey": "FeedMode", "ParameterValue": "simulated"},
        {"ParameterKey": "EnableEmailAlerts", "ParameterValue": "false", "ResolvedValue": "private"},
        {"ParameterKey": "LogRetentionDays", "ParameterValue": "7"},
        {"ParameterKey": "AlertEmailHashes", "ParameterValue": "private"},
        {"ParameterKey": "Unknown", "ParameterValue": "private"},
        {"ParameterKey": "TrustedProxyRoleName", "ParameterValue": "private"},
        {"ParameterKey": "AlertCooldownSeconds", "ParameterValue": "private"},
    ]}]}
    cf.describe_stack_resource.return_value = {"StackResourceDetail": {"PhysicalResourceId": "test"}}
    gateway.get_stage.return_value = {"deploymentId": "v123", "variables": {"secret": "private"}}
    gateway.get_deployment.return_value = {"apiSummary": {"/create-trip": {"POST": {
        "authorizationType": "AWS_IAM", "apiKeyRequired": False, "anything": "private"}}}}
    result = inventory(cf, gateway, "stack", "/api")
    gateway.get_deployment.assert_called_once_with(restApiId="test", deploymentId="v123", embed=["apisummary"])
    assert "private" not in json.dumps(result)
    assert result["stackParameters"] == {"FeedMode": "simulated", "EnableEmailAlerts": "false", "LogRetentionDays": "7"}
    assert result["omittedParameterCount"] == 4
    assert result["operatorConfirmed"]["publicAuth"] == "HTTP Basic"
    assert result["routes"] == [{"method": "POST", "stagePath": "/dev/create-trip",
                                 "expectedPublicPath": "/api/create-trip", "authorization": "AWS_IAM",
                                 "apiKeyRequired": False}]
    gateway.get_deployment.return_value = {"apiSummary": {"/private": {"GET": {}}}}
    with pytest.raises(ValueError, match="Unreviewed route"):
        inventory(cf, gateway, "stack", "/")
    gateway.get_stage.return_value["canarySettings"] = {"percentTraffic": 10}
    with pytest.raises(ValueError, match="stage configuration"):
        inventory(cf, gateway, "stack", "/")

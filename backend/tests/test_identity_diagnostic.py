import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).parents[1] / "src" / "trip_identity.py"
SIGNER = "arn:aws:sts::123456789012:assumed-role/fixture"


def sample(subject):
    return {"requestContext": {"authorizer": {"jwt": {"claims": {"iss": "fixture", "sub": subject}}}},
            "headers": {"Authorization": "Basic private-fixture"}, "body": "private-fixture"}


@pytest.mark.parametrize("data,role,present,source,ambiguous", [
    ("invalid private-fixture", "", False, "none", True),
    ({}, "", False, "none", True),
    (sample([]), "", False, "none", True),
    (sample("first"), "", True, "jwt_claims", False),
    ([sample("first"), sample("first")], "", True, "jwt_claims", True),
    ([sample("first"), sample("second")], "", True, "jwt_claims", False),
    ({"requestContext": {"identity": {"userArn": SIGNER + "/session"}}}, "", True, "iam_arn", True),
    ({"requestContext": {"identity": {"userArn": SIGNER + "/session"}}}, SIGNER, False, "none", True),
    ({"requestContext": {"identity": {"userArn": SIGNER + "/fog-" + "a"*32}}},
     SIGNER, True, "trusted_proxy", False),
])
def test_offline_diagnostic_only_emits_classification(data, role, present, source, ambiguous):
    result = subprocess.run([sys.executable, str(SCRIPT)], text=True, capture_output=True,
                            input=data if isinstance(data, str) else json.dumps(data),
                            env={**os.environ, "TRUSTED_PROXY_ROLE_ARN": role, "REQUIRE_UNIQUE_IDENTITY": "true"})
    assert result.stderr == ""
    assert json.loads(result.stdout) == {"identityPresent": present, "source": source,
                                         "sharedOrAmbiguous": ambiguous}
    assert result.returncode == int(ambiguous)

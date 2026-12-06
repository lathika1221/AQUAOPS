"""The SQS image smoke script must refuse any environment that could reach real AWS."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "p2_sqs_lambda_image_smoke.py"
spec = importlib.util.spec_from_file_location("p2_sqs_lambda_image_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

LOCAL = {"AWS_ENDPOINT_URL": "http://127.0.0.1:5055", "AWS_ACCESS_KEY_ID": "testing",
         "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "ap-southeast-2"}


@pytest.mark.parametrize("endpoint", ["http://127.0.0.1:5055", "http://localhost:5055/", "http://[::1]:5055"])
def test_local_moto_env_is_accepted(endpoint):
    assert smoke.check_local_moto_env({**LOCAL, "AWS_ENDPOINT_URL": endpoint}) == endpoint.rstrip("/")


@pytest.mark.parametrize("change", [
    {"AWS_ENDPOINT_URL": ""},
    {"AWS_ENDPOINT_URL": "https://sqs.ap-southeast-2.amazonaws.com"},
    {"AWS_ENDPOINT_URL": "http://10.0.0.5:5055"},
    {"AWS_ENDPOINT_URL": "http://moto.example.com:5055"},
    {"AWS_ENDPOINT_URL": "https://127.0.0.1:5055"},
    {"AWS_ENDPOINT_URL_SQS": "https://sqs.ap-southeast-2.amazonaws.com"},
    {"AWS_ACCESS_KEY_ID": "AKIAREALKEY"},
    {"AWS_SECRET_ACCESS_KEY": "not-testing"},
    {"AWS_SESSION_TOKEN": "token"},
    {"AWS_PROFILE": "prod"},
    {"AWS_ROLE_ARN": "arn:aws:iam::123456789012:role/x"},
    {"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://169.254.170.2/creds"},
    {"AWS_DEFAULT_REGION": ""},
])
def test_environment_that_could_reach_aws_is_refused(change):
    env = {k: v for k, v in {**LOCAL, **change}.items() if v != "" or k == "AWS_ENDPOINT_URL"}
    with pytest.raises(smoke.NotLocalMoto):
        smoke.check_local_moto_env(env)


def test_unset_endpoint_is_refused():
    env = dict(LOCAL)
    del env["AWS_ENDPOINT_URL"]
    with pytest.raises(smoke.NotLocalMoto):
        smoke.check_local_moto_env(env)


def test_no_server_is_refused():
    with pytest.raises(smoke.NotLocalMoto):
        smoke.check_moto_answers("http://127.0.0.1:9", timeout_s=0.5)


def test_lambda_event_shape_parses():
    from aquaops_aws.lambdas.sqs_event import parse_event

    msg = {"MessageId": "m-1", "ReceiptHandle": "rh", "Body": '{"a":1}', "MD5OfBody": "x",
           "Attributes": {"ApproximateReceiveCount": "1", "SentTimestamp": "1764950400000",
                          "SequenceNumber": "18888888888888888888", "MessageGroupId": "g-1"}}
    [rec] = parse_event(smoke.lambda_sqs_event([msg], "arn:aws:sqs:ap-southeast-2:000000000000:q.fifo", "ap-southeast-2"))
    assert (rec.message_id, rec.message_group_id, rec.sequence_number) == ("m-1", "g-1", "18888888888888888888")
    assert rec.body == b'{"a":1}'

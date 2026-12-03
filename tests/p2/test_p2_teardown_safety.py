"""Teardown safety (scripts/p2_teardown.sh + scripts/p2_destroy_plan_check.py) without AWS.

`aws` and `terraform` are replaced by stub executables on PATH that log every call and answer from
fixtures, so these tests prove the script's control flow: the approved account is checked, a destroy
is only applied from a reviewed, unchanged, recent saved plan, shared account-level DMS roles and
non-delete actions are refused, resources outside Terraform are reported and never deleted, and
leftovers make the run fail. Nothing here contacts AWS or runs real Terraform.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "p2_teardown.sh"
ACCOUNT, REGION = "111122223333", "us-east-1"
spec = importlib.util.spec_from_file_location("p2_destroy_plan_check", ROOT / "scripts" / "p2_destroy_plan_check.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)  # type: ignore[union-attr]

TAGS = {"project": "aquaops", "environment": "dev"}


def rc(address: str, rtype: str, before: dict, actions=("delete",)) -> dict:
    return {"address": address, "mode": "managed", "type": rtype, "name": address.rsplit(".", 1)[-1],
            "change": {"actions": list(actions), "before": before, "after": None}}


def plan(changes: list[dict] | None = None, account: str = ACCOUNT, region: str = REGION, env: str = "dev") -> dict:
    changes = changes if changes is not None else [
        rc("module.kinesis.aws_kinesis_stream.this", "aws_kinesis_stream",
           {"name": "aquaops-dev-telemetry", "arn": "arn:aws:kinesis:us-east-1:111122223333:stream/aquaops-dev-telemetry", "tags_all": TAGS}),
        rc("module.lake.aws_s3_bucket.lake", "aws_s3_bucket",
           {"bucket": "aquaops-dev-lake-x", "arn": "arn:aws:s3:::aquaops-dev-lake-x", "tags_all": TAGS}),
        rc("module.iam.aws_iam_role.glue", "aws_iam_role",
           {"name": "aquaops-dev-glue", "arn": "arn:aws:iam::111122223333:role/aquaops-dev-glue", "tags_all": TAGS}),
        rc("module.lake.aws_s3_bucket_policy.lake", "aws_s3_bucket_policy", {"bucket": "aquaops-dev-lake-x"}),
    ]
    resources = [{"address": c["address"], "values": c["change"]["before"]} for c in changes]
    return {"format_version": "1.2", "terraform_version": "1.17.2",
            "variables": {"allowed_account_ids": {"value": [account]}, "region": {"value": region}, "env": {"value": env}},
            "resource_changes": changes,
            "prior_state": {"values": {"root_module": {"resources": [], "child_modules": [{"resources": resources}]}}}}


# ------------------------------------------------------------------ checker unit tests
def test_clean_destroy_plan_passes():
    r = checker.review(plan(), ACCOUNT, REGION, "dev", tagged_arns=[])
    assert r["ok"], r["problems"]
    assert r["deletes"] == 4 and r["deletes_by_type"]["aws_kinesis_stream"] == 1


@pytest.mark.parametrize("role", ["dms-vpc-role", "dms-cloudwatch-logs-role"])
def test_shared_dms_roles_are_never_destroyed(role):
    p = plan()
    p["resource_changes"].append(rc("data_or_mistake.aws_iam_role.dms", "aws_iam_role", {"name": role, "tags_all": TAGS}))
    p["resource_changes"].append(rc("x.aws_iam_role_policy_attachment.dms", "aws_iam_role_policy_attachment", {"role": role}))
    r = checker.review(p, ACCOUNT, REGION, "dev")
    assert not r["ok"] and sum(role in x for x in r["problems"]) == 2


def test_account_stack_addresses_are_refused():
    p = plan()
    p["resource_changes"].append(rc("module.account.aws_iam_role.x", "aws_iam_role", {"name": "x", "tags_all": TAGS}))
    assert any("account-level stack" in x for x in checker.review(p, ACCOUNT, REGION, "dev")["problems"])


@pytest.mark.parametrize("actions", [("create",), ("update",), ("delete", "create"), ("create", "delete")])
def test_non_delete_actions_are_refused(actions):
    p = plan()
    p["resource_changes"][0]["change"]["actions"] = list(actions)
    r = checker.review(p, ACCOUNT, REGION, "dev")
    assert not r["ok"] and any("not a pure delete" in x for x in r["problems"])


@pytest.mark.parametrize("tags, needle", [({"project": "aquaops", "environment": "dev", "shared": "true"}, "shared=true"),
                                          ({"project": "other", "environment": "dev"}, "project='other'"),
                                          ({"project": "aquaops", "environment": "prod"}, "environment='prod'")])
def test_foreign_or_shared_tags_are_refused(tags, needle):
    p = plan()
    p["resource_changes"][0]["change"]["before"]["tags_all"] = tags
    assert any(needle in x for x in checker.review(p, ACCOUNT, REGION, "dev")["problems"])


def test_wrong_account_region_or_empty_plan_is_refused():
    assert not checker.review(plan(account="999999999999"), ACCOUNT, REGION, "dev")["ok"]
    assert not checker.review(plan(region="eu-west-1"), ACCOUNT, REGION, "dev")["ok"]
    assert not checker.review(plan(env="prod"), ACCOUNT, REGION, "dev")["ok"]
    assert not checker.review(plan(changes=[]), ACCOUNT, REGION, "dev")["ok"]
    assert not checker.review(plan(), "12345", REGION, "dev")["ok"]


def test_resources_outside_terraform_are_reported_not_deleted():
    extra = "arn:aws:logs:us-east-1:111122223333:log-group:dms-tasks-aquaops-dev-dms"
    r = checker.review(plan(), ACCOUNT, REGION, "dev",
                       tagged_arns=["arn:aws:kinesis:us-east-1:111122223333:stream/aquaops-dev-telemetry", extra])
    assert r["ok"] and r["outside_terraform"] == [extra]



def _bash_executables() -> tuple[Path, Path | None]:
    if os.name != "nt":
        bash = shutil.which("bash")
        if not bash:
            raise RuntimeError("Bash executable not found")
        return Path(bash), None

    candidates = []
    override = os.environ.get("AQUAOPS_TEST_BASH")
    if override:
        candidates.append(Path(override))

    git = shutil.which("git")
    if git:
        for parent in Path(git).resolve().parents:
            if parent.name.lower() == "git":
                candidates.append(parent / "bin" / "bash.exe")

    for base in (
        Path(os.environ.get("ProgramFiles", "C:/Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")),
    ):
        candidates.append(base / "Git" / "bin" / "bash.exe")

    bash = next((x for x in candidates if x.is_file()), None)
    if bash is None:
        raise RuntimeError("Git Bash was not found")

    cygpath = bash.parent.parent / "usr" / "bin" / "cygpath.exe"
    if not cygpath.is_file():
        raise RuntimeError(f"cygpath was not found: {cygpath}")

    return bash, cygpath


def _cygpath_to_unix(value: str | Path, cygpath: Path | None) -> str:
    if os.name != "nt":
        return str(value)
    if cygpath is None:
        raise RuntimeError("cygpath is required on Windows")

    result = subprocess.run(
        [str(cygpath), "-u", str(value)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _cygpath_path_list(value: str, cygpath: Path) -> str:
    result = subprocess.run(
        [str(cygpath), "-u", "-p", value],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


# ------------------------------------------------------------------ script tests with stubbed aws/terraform
AWS_STUB = r'''#!/usr/bin/env bash
echo "aws $*" >> "$STUB_LOG"
case "$*" in
  *"sts get-caller-identity"*) echo "$STUB_ACCOUNT" ;;
  *"resourcegroupstaggingapi get-resources"*) cat "$STUB_TAGGED" 2>/dev/null || true ;;
  *) : ;;
esac
'''
TF_STUB = r'''#!/usr/bin/env bash
echo "terraform $*" >> "$STUB_LOG"
for a in "$@"; do case "$a" in -out=*) printf 'saved-plan-%s' "$RANDOM" > "${a#-out=}" ;; esac; done
case "$*" in
  *" plan "*) echo "  # module.kinesis.aws_kinesis_stream.this will be destroyed"; echo "Plan: 0 to add, 0 to change, 4 to destroy." ;;
  *" show -json "*) cat "$STUB_PLAN_JSON" ;;
  *" state list"*) cat "$STUB_STATE" 2>/dev/null || true ;;
  *" output "*) exit 1 ;;
  *) : ;;
esac
'''


@pytest.fixture()
def stubs(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("aws", AWS_STUB), ("terraform", TF_STUB)):
        f = bindir / name
        f.write_text(body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    planfile = tmp_path / "plan.json"
    planfile.write_text(json.dumps(plan()))
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "STUB_LOG": str(tmp_path / "calls.log"),
           "STUB_ACCOUNT": ACCOUNT, "STUB_PLAN_JSON": str(planfile), "STUB_TAGGED": str(tmp_path / "tagged.txt"),
           "STUB_STATE": str(tmp_path / "state.txt")}
    env.pop("AWS_PROFILE", None)

    env["PATH"] = os.environ.get("PATH", "")
    bash, cygpath = _bash_executables()

    class S:
        path = tmp_path
        e = env

        @staticmethod
        def run(*args: str) -> subprocess.CompletedProcess:
            run_env = dict(env)

            if os.name == "nt":
                script = _cygpath_to_unix(SCRIPT, cygpath)
                bindir_unix = _cygpath_to_unix(bindir, cygpath)
                native_path = _cygpath_path_list(env["PATH"], cygpath)

                run_env["PATH"] = ":".join(
                    [bindir_unix, "/usr/bin", "/bin", native_path]
                )

                for key in ("STUB_LOG", "STUB_PLAN_JSON", "STUB_TAGGED", "STUB_STATE"):
                    run_env[key] = _cygpath_to_unix(env[key], cygpath)

                run_env["PYTHON"] = _cygpath_to_unix(sys.executable, cygpath)

                converted_args = []
                path_argument = False
                for arg in args:
                    if path_argument:
                        converted_args.append(_cygpath_to_unix(arg, cygpath))
                        path_argument = False
                    else:
                        converted_args.append(arg)
                        path_argument = arg in ("--review-dir", "--apply-reviewed")
            else:
                script = str(SCRIPT)
                run_env["PATH"] = f"{bindir}:{env.get('PATH', '')}"
                run_env["PYTHON"] = sys.executable
                converted_args = list(args)

            return subprocess.run(
                [str(bash), script, *converted_args],
                env=run_env,
                capture_output=True,
                text=True,
                timeout=60,
            )

        @staticmethod
        def calls() -> str:
            p = tmp_path / "calls.log"
            return p.read_text() if p.exists() else ""
    return S


def _review(stubs, **kw) -> Path:
    d = stubs.path / "review"
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--review-dir", str(d))
    assert r.returncode == 0, r.stdout + r.stderr
    return d


MUTATING = re.compile(r"terraform .*\bapply\b|update-event-source-mapping|stop-replication-task|cancel-job-run|delete-log-group")


@pytest.mark.parametrize("args, msg", [
    (["--account", "12345", "--region", REGION], "12-digit"),
    (["--account", ACCOUNT], "--region is required"),
    (["--account", ACCOUNT, "--region", REGION, "--yes"], "never planned and applied in one step"),
    (["--account", ACCOUNT, "--region", REGION, "--apply-reviewed", "/nonexistent"], "also needs --yes"),
])
def test_argument_guards(stubs, args, msg):
    r = stubs.run(*args)
    assert r.returncode != 0 and msg in r.stderr
    assert "terraform" not in stubs.calls()


def test_wrong_credentials_are_refused_before_any_terraform(stubs):
    stubs.e["STUB_ACCOUNT"] = "999988887777"
    r = stubs.run("--account", ACCOUNT, "--region", REGION)
    assert r.returncode != 0 and "not the approved" in r.stderr
    assert "terraform" not in stubs.calls()


def test_review_changes_nothing_and_reports_outside_terraform(stubs):
    (stubs.path / "tagged.txt").write_text("arn:aws:kinesis:us-east-1:111122223333:stream/aquaops-dev-telemetry\t"
                                           "arn:aws:sqs:us-east-1:111122223333:handmade-queue\n")
    d = _review(stubs)
    assert not MUTATING.search(stubs.calls()), stubs.calls()
    assert "-out=" in stubs.calls() and "plan -destroy" in stubs.calls()
    rv = json.loads((d / "review.json").read_text())
    assert rv["ok"] and rv["outside_terraform"] == ["arn:aws:sqs:us-east-1:111122223333:handmade-queue"]
    env = (d / "review.env").read_text()
    assert f"account={ACCOUNT}" in env and re.search(r"plan_sha256=[0-9a-f]{64}", env)


def test_review_refuses_a_plan_that_deletes_shared_dms_roles(stubs):
    p = plan()
    p["resource_changes"].append(rc("module.x.aws_iam_role.dms_vpc", "aws_iam_role", {"name": "dms-vpc-role", "tags_all": TAGS}))
    Path(stubs.e["STUB_PLAN_JSON"]).write_text(json.dumps(p))
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--review-dir", str(stubs.path / "rv"))
    assert r.returncode != 0 and "dms-vpc-role" in r.stdout + r.stderr
    assert not MUTATING.search(stubs.calls())


def test_apply_refuses_a_plan_changed_after_review(stubs):
    d = _review(stubs)
    (d / "destroy.tfplan").write_text("tampered")
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--apply-reviewed", str(d), "--yes")
    assert r.returncode != 0 and "changed after the review" in r.stderr
    assert not MUTATING.search(stubs.calls())


def test_apply_refuses_a_stale_review(stubs):
    d = _review(stubs)
    env = (d / "review.env").read_text()
    (d / "review.env").write_text(re.sub(r"created_epoch=\d+", "created_epoch=1000", env))
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--apply-reviewed", str(d), "--yes")
    assert r.returncode != 0 and "older than" in r.stderr
    assert not MUTATING.search(stubs.calls())


def test_apply_refuses_another_region_than_reviewed(stubs):
    d = _review(stubs)
    r = stubs.run("--account", ACCOUNT, "--region", "us-west-2", "--apply-reviewed", str(d), "--yes")
    assert r.returncode != 0 and "review was made for" in r.stderr


def test_apply_uses_exactly_the_saved_plan_and_verifies_nothing_is_left(stubs):
    d = _review(stubs)
    before = stubs.calls()
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--apply-reviewed", str(d), "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    new = stubs.calls()[len(before):]
    applies = [line for line in new.splitlines() if re.search(r"terraform .*\bapply\b", line)]
    _, cygpath = _bash_executables()
    expected_root = _cygpath_to_unix(ROOT, cygpath)
    expected_plan = _cygpath_to_unix(d / "destroy.tfplan", cygpath)
    assert applies == [
        f"terraform -chdir={expected_root}/infra/terraform/envs/dev apply -input=false {expected_plan}"
    ]
    assert " plan " not in new                                     # never re-planned at apply time
    assert "state list" in new and "delete-log-group" not in new  # no sweep without --sweep-logs
    assert "no tagged resources remain" in r.stdout


def test_apply_fails_when_resources_remain(stubs):
    d = _review(stubs)
    (stubs.path / "tagged.txt").write_text("arn:aws:sqs:us-east-1:111122223333:handmade-queue\n")
    (stubs.path / "state.txt").write_text("module.lake.aws_s3_bucket.lake\n")
    r = stubs.run("--account", ACCOUNT, "--region", REGION, "--apply-reviewed", str(d), "--yes")
    assert r.returncode == 1 and "STILL PRESENT" in r.stdout and "STILL IN STATE" in r.stdout


def test_script_never_targets_the_account_stack_or_deletes_iam():
    s = SCRIPT.read_text()
    assert "infra/terraform/account" not in s and "delete-role" not in s and "detach-role-policy" not in s
    assert "-auto-approve" not in s and "destroy -auto" not in s


def test_no_workflow_applies_or_destroys_terraform_or_pushes_images():
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        text = wf.read_text()
        code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        assert not re.search(r"terraform\s+(-chdir=\S+\s+)?(apply|destroy|import)\b", code), wf.name
        assert "p2_teardown" not in code and "docker push" not in code and "ecr get-login" not in code, wf.name
        assert "aws-actions/configure-aws-credentials" not in code, wf.name

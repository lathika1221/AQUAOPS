"""Static guards for the P1 public read-only deployment (deploy/p1). No Docker needed.

The live checks (replay, DB-enforced read-only role, health, exposure) run in
deploy/p1/scripts/smoke-local.sh (CI: p1-ci compose-smoke job) and tests/integration/test_it_public_readonly.py.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
P1 = ROOT / "deploy" / "p1"
PUBLIC = yaml.safe_load((P1 / "compose.public.yaml").read_text())
LOCAL = yaml.safe_load((ROOT / "compose.yaml").read_text())
SVC = PUBLIC["services"]

# Applied migrations are append-only: their bytes must never change (the migrate tool also refuses
# to run when an applied file's checksum differs). Values: sha256 of the files on main before P1 public work.
PINNED_MIGRATIONS = {
    "V001__core_schema.sql": "14347aa4369f8f55686fac6b800ec9d33119975f4eb13924e97f852294507a31",
    "V002__roles_and_dashboard_views.sql": "56cf604e96f0f2a2c0142c8b5446fa1c7d833fdca5763c383de14ef60e073b2a",
    "V003__consumer_health_db_latency.sql": "749954a4f7cb4173a169e4e8148658188e0c9bb9fbbb1574af0946755d66e7d9",
    "V004__checkpoint_revision_and_advisory_check.sql": "8e28be9e652f47e2703ff63cf410f5e3b4bb7ed01d18d114813b79b779ceaeeb",
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_no_service_publishes_a_host_port():
    assert [n for n, s in SVC.items() if s.get("ports")] == []


def test_internal_services_only_on_the_internal_network():
    assert PUBLIC["networks"]["internal"]["internal"] is True
    for name in ("timescaledb", "redpanda", "consumer", "migrate", "replay"):
        assert SVC[name]["networks"] == ["internal"], name
    assert sorted(SVC["dashboard"]["networks"]) == ["edge", "internal"]
    assert SVC["cloudflared"]["networks"] == ["edge"]
    assert SVC["prepare"]["network_mode"] == "none"


def test_redpanda_has_no_external_listener():
    cmd = " ".join(SVC["redpanda"]["command"])
    assert "external://" not in cmd and "19092" not in cmd and "advertise-kafka-addr=internal://redpanda:9092" in cmd


def test_dashboard_is_read_only_and_holds_only_the_public_credential():
    env = SVC["dashboard"]["environment"]
    assert env["AQUAOPS_PUBLIC_READONLY"] == "1"
    keys = set(env)
    assert {"AQUAOPS_DB_PUBLIC_USER", "AQUAOPS_DB_PUBLIC_PASSWORD_FILE"} <= keys
    for forbidden in ("READER", "APP", "OWNER"):
        assert not [k for k in keys if f"AQUAOPS_DB_{forbidden}_" in k], forbidden
    assert SVC["dashboard"]["secrets"] == ["db_public_password"]
    cmd = SVC["dashboard"]["command"]
    assert cmd[0] == "dashboard" and "--server.maxUploadSize=1" in cmd and "--client.showErrorDetails=none" in cmd


def test_least_privilege_secrets_per_service():
    assert SVC["consumer"]["secrets"] == ["db_app_password"]
    assert SVC["replay"]["secrets"] == ["db_app_password"]
    assert SVC["timescaledb"]["secrets"] == ["db_owner_password"]
    assert SVC["cloudflared"]["secrets"] == ["cloudflare_tunnel_token"]
    assert "AQUAOPS_DB_READER_USER" not in SVC["migrate"]["environment"]   # no acknowledgement login in public


def test_no_secret_values_in_compose_or_env_example():
    for name, s in SVC.items():
        for k, v in (s.get("environment") or {}).items():
            if re.search(r"PASSWORD|TOKEN|SECRET", k):
                assert k.endswith("_FILE") and str(v).startswith("/run/secrets/"), (name, k)
    example = (P1 / ".env.public.example").read_text()
    for line in example.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0]
            assert k == "AQUAOPS_P1_SECRETS_DIR" or not re.search(r"PASSWORD|TOKEN|SECRET", k), k
    assert re.search(r"^AQUAOPS_P1_PUBLIC_HOSTNAME=$", example, re.M), "no hostname may be invented"


def test_replay_and_tunnel_are_opt_in_profiles():
    assert SVC["replay"]["profiles"] == ["init"] and SVC["replay"]["restart"] == "no"
    assert SVC["prepare"]["profiles"] == ["init"]
    assert SVC["cloudflared"]["profiles"] == ["tunnel"]
    for name in ("timescaledb", "redpanda", "consumer", "dashboard"):
        assert SVC[name]["restart"] == "unless-stopped" and "healthcheck" in SVC[name], name
        assert "profiles" not in SVC[name]


def test_hardening_and_log_rotation():
    for name, s in SVC.items():
        assert "no-new-privileges:true" in s["security_opt"], name
        assert s["logging"]["options"]["max-size"] == "10m", name
        assert ":latest" not in s["image"] and ":" in s["image"], name
    for name in ("consumer", "dashboard", "migrate", "replay", "cloudflared"):
        assert SVC[name]["cap_drop"] == ["ALL"] and SVC[name]["read_only"] is True, name
    assert "--metrics" in SVC["cloudflared"]["command"] and "127.0.0.1:20241" in SVC["cloudflared"]["command"]


def test_local_compose_is_unchanged_in_behaviour():
    """The local stack keeps its loopback ports and the acknowledgement-capable dashboard."""
    svc = LOCAL["services"]
    assert svc["dashboard"]["ports"] == ["127.0.0.1:8501:8501"]
    assert "AQUAOPS_PUBLIC_READONLY" not in json.dumps(LOCAL)
    assert all(p.startswith("127.0.0.1:") for s in svc.values() for p in s.get("ports", []))


def test_applied_migrations_are_unchanged():
    got = {p.name: _sha(p) for p in sorted((ROOT / "db" / "migrations").glob("V00[1-4]__*.sql"))}
    assert got == PINNED_MIGRATIONS


def test_public_migration_grants_select_only():
    sql = (ROOT / "db" / "migrations" / "V005__public_readonly_demo_role.sql").read_text()
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    grants = re.findall(r"GRANT\s+(.+?)\s+ON\s+(.+?)\s+TO\s+aquaops_public_reader", code, re.S | re.I)
    assert grants and {g[0].strip().upper() for g in grants} <= {"SELECT", "USAGE"}
    assert not re.search(r"GRANT\s+aquaops_(writer|dashboard)", code, re.I)
    assert re.search(r"ALTER DEFAULT PRIVILEGES IN SCHEMA aquaops_public GRANT SELECT ON TABLES TO aquaops_public_reader", code)
    for hidden in ("detector_state", "incident_state", "kafka_offset", "detail", "streams"):
        assert not re.search(rf"\b{hidden}\b", code), f"{hidden} must not appear in the public views"
    assert "NULL::text AS acknowledged_by" in code and "NULL::text AS operator_note" in code


def test_sshd_and_docker_daemon_hardening_files():
    sshd = (P1 / "host-setup" / "files" / "sshd-10-aquaops.conf").read_text()
    for line in ("PasswordAuthentication no", "KbdInteractiveAuthentication no", "PermitRootLogin no",
                 "AuthenticationMethods publickey", "AllowUsers @ADMIN_USER@"):
        assert re.search(rf"^{line}$", sshd, re.M), line
    daemon = json.loads((P1 / "host-setup" / "files" / "daemon.json").read_text())
    assert daemon["log-opts"] == {"max-size": "10m", "max-file": "5"} and daemon["no-new-privileges"] is True
    setup = (P1 / "host-setup" / "setup-host.sh").read_text()
    assert "ufw default deny incoming" in setup and "AQUAOPS_SSH_ALLOW_ANY" in setup
    assert re.search(r"ufw allow from \"\$c\" to any port \"\$SSH_PORT\" proto tcp", setup)
    assert not re.search(r"ufw allow (80|443|8501|5432|9092)", setup)
    # provider images differ: refuse firewalld beside ufw and an sshd_config that skips the drop-in,
    # and check the effective sshd values (sshd -T) before reloading
    assert "firewalld" in setup and "sshd_config\\.d/\\*\\.conf" in setup
    assert "verify_sshd_effective || die" in setup and "sshd -T -C" in setup
    for kv in ("passwordauthentication no", "permitrootlogin no", "authenticationmethods publickey", "allowusers $ADMIN"):
        assert kv in setup, kv



def test_firewall_modes_default_to_ufw_and_provider_mode_never_flushes():
    setup = (P1 / "host-setup" / "setup-host.sh").read_text()
    assert 'FW_MODE="${AQUAOPS_FIREWALL_MODE:-ufw}"' in setup                  # other providers keep ufw
    assert "ufw|provider-sg" not in setup and "must be ufw (default) or provider-sg" in setup
    assert "needs AQUAOPS_PROVIDER_SECURITY_GROUP" in setup                     # explicit opt-in with the group name
    ufw_branch, _, sg_branch = setup.partition('if [ "$FW_MODE" = ufw ]; then')[2].partition("\nelse\n")
    assert "ufw default deny incoming" in ufw_branch and "ufw --force enable" in ufw_branch
    sg_branch = sg_branch.split("\nfi\n", 1)[0]
    assert "ufw --force disable" in sg_branch and "ufw allow" not in sg_branch
    # no indiscriminate rule flushes or kernel networking changes anywhere in host setup
    code = "\n".join(l for l in setup.splitlines() if not l.lstrip().startswith("#"))
    for forbidden in ("iptables -F", "iptables --flush", "iptables -X", "nft flush", "ip_forward", "sysctl -w",
                      "ufw reset", "systemctl stop docker", '"iptables": false'):
        assert forbidden not in code, forbidden
    assert "0.0.0.0/0|::/0" in setup                                            # SSH-from-anywhere still refused
    daemon = json.loads((P1 / "host-setup" / "files" / "daemon.json").read_text())
    assert "iptables" not in daemon                                              # Docker keeps managing its rules
    unit = (P1 / "host-setup" / "files" / "aquaops-p1.service").read_text()
    assert "p1.sh up" in unit and "init.sh" not in unit       # boot never replays


def test_gitignore_covers_host_secrets():
    out = subprocess.run(["git", "check-ignore", "deploy/p1/.env.public", "deploy/p1/secrets/x", "deploy/p1/state/x"],
                         cwd=ROOT, capture_output=True, text=True)
    if out.returncode == 128:
        pytest.skip("not a git checkout")
    assert len(out.stdout.split()) == 3


@pytest.mark.parametrize("script", sorted(p.name for p in (P1 / "scripts").glob("*.sh")) +
                         ["../host-setup/setup-host.sh", "../host-setup/monitor.sh"])
def test_scripts_parse_and_pass_shellcheck(script):
    path = P1 / "scripts" / script
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    if shutil.which("shellcheck"):
        r = subprocess.run(["shellcheck", "-x", "-P", str(P1 / "scripts"), str(path)], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout


def test_destructive_scripts_require_confirmation():
    for name, flag in (("init.sh", "--reset"), ("restore.sh", "--confirm"), ("teardown.sh", "--purge"), ("demo-evidence.sh", "--confirm")):
        text = (P1 / "scripts" / name).read_text()
        assert '"$P1_PROJECT"' in text and "--confirm" in text, name

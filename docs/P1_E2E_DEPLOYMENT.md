# P1 public demo on E2E Networks (Chennai, C3.8GB, Ubuntu 24.04)

> **CLOUD DEPLOYMENT PAUSED (1 December 2026).** The owner has no budget for recurring hosting. This
> runbook is kept unchanged for later use. Do not start it until the owner explicitly approves a hosting
> budget and the deployment. Until then, demonstrate the platform locally with
> [LOCAL_DEMO_RUNBOOK.md](LOCAL_DEMO_RUNBOOK.md).

Status: **PREPARED · BLOCKED BY OWNER INPUT · NOT DEPLOYED.** No E2E node, security group, reserved
IP, domain, DNS record or Cloudflare Tunnel has been created by this repository or its maintainers'
tooling. This file adapts the provider-neutral runbook in [P1_PUBLIC_DEPLOYMENT.md](P1_PUBLIC_DEPLOYMENT.md)
and [deploy/p1/README.md](../deploy/p1/README.md) to E2E Networks. Nothing in the stack itself is
provider-specific.

Everything the dashboard shows is **simulated** (synthetic = true). The platform monitors only and
cannot control equipment.

## 1. Selected node and what the official sources say

Facts below were read on 2026-12-01 from E2E's own pages. Where E2E's pages are silent or disagree,
that is stated; check the console before you click **Create**.

| Item | Value | Source |
|---|---|---|
| Plan | C3.8GB: 4 vCPU (≥ 2.8 GHz), 8 GB RAM, **100 GB NVMe SSD** | [e2enetworks.com/pricing](https://www.e2enetworks.com/pricing), [pricing.md](https://www.e2enetworks.com/pricing.md) |
| List price | **₹4.70 per hour, ₹3,422.00 per month**, excluding 18 % GST | same pages ("all prices exclude GST (18%)") |
| Console estimate seen by the owner | ₹3,423.70 per month | owner's console, 2026-12-01 (₹1.70 above the list figure; the monthly figure is not hourly × 730 = ₹3,431) |
| Regions | Delhi NCR and Chennai; one rate card, no per-region price shown | [pricing.md](https://www.e2enetworks.com/pricing.md) |
| Metering | pricing.md: "metered per minute, with no minimum billing period"; the compute page says "billed hourly". The pages disagree; the statement is the record. | [pricing.md](https://www.e2enetworks.com/pricing.md), [cloud-compute-vms](https://www.e2enetworks.com/cloud-compute-vms) |
| Powered-off node | **Still billed** for C3 ("only stopping an E1-series node pauses its compute charge"). Only deleting the node stops the charge. | [Billing FAQ](https://docs.e2enetworks.com/myaccount/billing/faq/) |
| Public IPv4 | Create-node flow offers "a default static public IPv4 address" for supported public-node configurations. Whether it is priced separately is not stated. Leave **Reserve IP** off: a reserved IP is ₹199.00 per calendar month. | [Create a node](https://docs.e2enetworks.com/docs/myaccount/node/getting-started/create-node/), [pricing](https://www.e2enetworks.com/pricing) |
| Egress traffic | Not stated for compute nodes on the pricing pages | — |
| VPC | Optional; not needed for P1 (single node) | [Create a node](https://docs.e2enetworks.com/docs/myaccount/node/getting-started/create-node/) |
| SSH | Keys optional but recommended; "Disable password-based SSH login" becomes available after a key is selected. Examples log in as `root`. A password link is emailed and expires after 168 hours. | [Create a node](https://docs.e2enetworks.com/docs/myaccount/node/getting-started/create-node/), [Connect to a Linux node](https://docs.e2enetworks.com/docs/myaccount/node/connect-to-node/linux-node/) |
| Emergency access | **Access Console** from the node page (not SSH, so sshd settings and the security group do not block it) | [Connect to a Linux node](https://docs.e2enetworks.com/docs/myaccount/node/connect-to-node/linux-node/) |
| Optional add-ons to leave off | Backups (paid), BitNinja (₹760 per month), Reserve IP, Encryption (cannot be disabled later) | create-node page, [pricing](https://www.e2enetworks.com/pricing) |
| Ubuntu 24.04 | The OS list is loaded from the portal, not the docs. `setup-host.sh` refuses any other release. | create-node page |

### Security groups (E2E docs)

* A node always has at least one security group. "The default security group is designed to allow
  broad inbound and outbound traffic", so the default group must **not** stay attached.
  ([Create a node](https://docs.e2enetworks.com/docs/myaccount/node/getting-started/create-node/),
  [Networking troubleshooting](https://docs.e2enetworks.com/docs/myaccount/node/troubleshoot/network/))
* Rules have Protocol (`ALL`, `All TCP`, `All UDP`, `ICMP`, `Custom TCP`, `Custom UDP`), Port Range and
  a source of `Any`, `VPC`, `Custom (Manual)` (single IPv4 or CIDR) or `My IP / Whitelist IP`
  (inbound only). At least one inbound and one outbound rule are required.
  ([Security Groups](https://docs.e2enetworks.com/docs/myaccount/network/security_grp/))
* Not stated by E2E: whether rules are stateful, whether changes apply without a reboot, and whether
  they filter the private address too. Section 4 checks the first two on the real node.

## 2. Security group `aquaops-p1-ssh` (owner, in the E2E console; free per the pricing pages)

1. MyAccount → **Network** → **Security Groups** → **Create Security Group**.
2. Security Group Name: `aquaops-p1-ssh`. Description: `AQUAOPS P1: SSH from owner IP only`.
3. Inbound rule: Protocol **Custom TCP**, Port Range **22**, Source **My IP / Whitelist IP**. Check that
   the filled value is one IPv4 address (enter it as `x.x.x.x/32` via **Custom (Manual)** if the field
   shows a wider range). Turn off any VPN first so the address is the one you will SSH from.
4. Add **no other inbound rule**. In particular nothing for 8501, 5432, 9092, 9644, and never `Any`
   (0.0.0.0/0) for 22. Cloudflare Tunnel is outbound-only, so the public site needs no inbound rule.
5. Outbound rule: Protocol **ALL**, destination **Any**. The node needs DNS (53), NTP (123/udp),
   HTTP/HTTPS for apt, Docker Hub, GitHub and PyPI (80/443), and Cloudflare Tunnel (7844 TCP and UDP).
6. **Create Group.** Do not use **Make Group Default**.
7. At node creation, under **Node Security**, pick `aquaops-p1-ssh` and remove `default`. After the node
   is up, open the node → **Security Group** tab and confirm `aquaops-p1-ssh` is the only group.

### Host firewall on E2E: security group only (`AQUAOPS_FIREWALL_MODE=provider-sg`)

E2E's guidance is to filter with security groups alone: "E2E recommends security groups alone, because
a firewall inside the node can conflict with their rules"
([iptables how-to](https://docs.e2enetworks.com/myaccount/node/how-to/open-or-close-a-port-with-iptables/));
"E2E recommends managing access with security groups alone"
([Security Group FAQ](https://docs.e2enetworks.com/myaccount/security-group/faq/)); the same advice is on the
[firewalld how-to](https://docs.e2enetworks.com/myaccount/node/how-to/open-or-close-a-port-with-firewalld/).
The docs do not say to flush iptables, and they say nothing about Docker. Security groups are additive
("traffic gets through if any one of them allows it"), which is why `aquaops-p1-ssh` must be the only group.

So on E2E, `setup-host.sh` runs with `AQUAOPS_FIREWALL_MODE=provider-sg AQUAOPS_PROVIDER_SECURITY_GROUP=aquaops-p1-ssh`:

* It does not configure ufw. If ufw is active it runs `ufw --force disable`, which removes only ufw's own
  rules. It does not flush iptables or nftables and does not touch Docker's chains or `net.ipv4.ip_forward`
  (checked in a privileged Ubuntu 24.04 container: Docker's `DOCKER-USER` and `nat DOCKER` rules and
  `ip_forward=1` survive `ufw disable`). Docker is restarted later in the same script and re-applies its own
  `FORWARD` policy.
* firewalld must not be running (the script refuses).
* Unchanged: key-only SSH, no root login, `AllowUsers aquaops`, the effective-`sshd -T` check, no
  published host ports in the compose file, `p1.sh exposure` and the 5-minute monitor that fails on any
  published port, internal-only Docker network for TimescaleDB and Redpanda, outbound-only tunnel.
* At the end it lists every non-loopback listening socket. Only sshd on 22 is expected.

The trade-off: the node has one inbound filter, not two. A wrong security group change (for example the
`default` group attached again) exposes whatever listens on the host. With the compose file publishing
nothing, that is sshd only, which still accepts only the admin user's key.

Other providers keep the default `AQUAOPS_FIREWALL_MODE=ufw` (ufw denies inbound and allows 22 from
`AQUAOPS_SSH_ALLOW_CIDRS`).

**Dynamic IP warning.** Many Indian home and mobile connections change public IP. When yours changes,
SSH stops working. Fix: edit the inbound rule of `aquaops-p1-ssh` to the new **My IP** and delete the old
one. No change is needed on the node in `provider-sg` mode.

## 3. Node creation choices (owner; billable, needs explicit approval)

Chennai · C3.8GB · Ubuntu 24.04 · **Hourly / on-demand** (not committed: committed plans are
non-refundable) · Backups **off** · VPC **off** · Reserve IP **off** · IPv6 **off** · BitNinja **off** ·
Encryption **off** · Security group `aquaops-p1-ssh` only · SSH key: the owner's **public** key added
under SSH Keys · **Disable password-based SSH login: on**.

## 4. First boot (exact commands)

Replace `<NODE_IP>` and `<APPROVED_SHA>`. Run nothing as a pasted secret: the only password typed is
the admin user's, on the node itself.

```bash
# 4.1 from your machine
ssh root@<NODE_IP>

# 4.2 on the node, as root: confirm the image, size and network
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release     # expect VERSION_ID="24.04"
nproc; free -h | sed -n 2p; df -h /                        # expect 4; about 7.5-7.8Gi total; ~97-99G size on /
ip -br -4 addr; ip -4 route get 1.1.1.1 | head -1          # note whether the public IPv4 is on the interface
ip -o link | awk '{print $2, $4, $5}'                      # note the MTU (1500 expected; see 4.8 if lower)
echo "SSH source seen by the node: ${SSH_CONNECTION%% *}"  # must equal the security group's /32
systemctl is-active firewalld 2>/dev/null                 # firewalld must not be active
ufw status                                                 # usually "inactive"; setup-host.sh switches it off if not
grep -n '^Include' /etc/ssh/sshd_config                    # expect: Include /etc/ssh/sshd_config.d/*.conf

# 4.3 admin user (setup-host.sh disables root SSH login and allows only this user)
adduser --disabled-password --gecos "" aquaops
usermod -aG sudo aquaops
install -d -m 0700 -o aquaops -g aquaops /home/aquaops/.ssh
install -m 0600 -o aquaops -g aquaops /root/.ssh/authorized_keys /home/aquaops/.ssh/authorized_keys
passwd aquaops        # strong password typed on the node only; used for sudo and Access Console
```

Keep the root session open. In a **second** terminal:

```bash
ssh aquaops@<NODE_IP>
sudo -v && echo "sudo ok"

# 4.4 checkout of the approved commit
sudo apt-get update -q && sudo apt-get install -y -q git
sudo install -d -o "$USER" -g "$USER" /opt/aquaops
git clone https://github.com/lathika1221/AQUAOPS.git /opt/aquaops/AQUAOPS
cd /opt/aquaops/AQUAOPS && git checkout --detach <APPROVED_SHA>
git rev-parse HEAD                                         # must print <APPROVED_SHA>

# 4.5 host hardening: dry run, then for real
MYIP="${SSH_CONNECTION%% *}/32"; echo "$MYIP"              # same address as the security group rule (logged only)
E2E=(AQUAOPS_ADMIN_USER="$USER" AQUAOPS_FIREWALL_MODE=provider-sg AQUAOPS_PROVIDER_SECURITY_GROUP=aquaops-p1-ssh AQUAOPS_SSH_ALLOW_CIDRS="$MYIP")
sudo "${E2E[@]}" deploy/p1/host-setup/setup-host.sh --check
sudo "${E2E[@]}" deploy/p1/host-setup/setup-host.sh
```

From a **third** terminal, prove you can still get in before closing the others:
`ssh aquaops@<NODE_IP> 'sudo sshd -T | grep -E "^(passwordauthentication|permitrootlogin|allowusers)"'`.
Then `exit` all sessions and log in again as `aquaops` (docker group membership).

```bash
# 4.6 settings, secrets, build, one-time initialization
cd /opt/aquaops/AQUAOPS
cp deploy/p1/.env.public.example deploy/p1/.env.public
sed -i "s/^AQUAOPS_UID=.*/AQUAOPS_UID=$(id -u)/; s/^AQUAOPS_GID=.*/AQUAOPS_GID=$(id -g)/" deploy/p1/.env.public
sudo deploy/p1/scripts/gen-secrets.sh
deploy/p1/scripts/p1.sh build
deploy/p1/scripts/init.sh
deploy/p1/scripts/p1.sh status
deploy/p1/scripts/p1.sh exposure

# 4.7 private preview (nothing public yet)
AQUAOPS_P1_EXTRA_COMPOSE=$PWD/deploy/p1/compose.preview.yaml deploy/p1/scripts/p1.sh up
#   on your machine: ssh -L 8502:127.0.0.1:8502 aquaops@<NODE_IP>   then open http://localhost:8502
deploy/p1/scripts/p1.sh up                                  # removes the preview port again

# 4.8 only if 4.2 showed an MTU below 1500 and image pulls or the tunnel hang:
#   add "mtu": <that value> to /etc/docker/daemon.json, then sudo systemctl restart docker

# 4.9 public: needs a Cloudflare account, a domain on Cloudflare and a tunnel the owner creates,
#     with the public hostname routed to http://dashboard:8501
sudo sh -c 'umask 022; cat > /srv/aquaops-p1/secrets/cloudflare_tunnel_token'   # paste, Enter, Ctrl-D
echo 'AQUAOPS_P1_TUNNEL=1' >> deploy/p1/.env.public
echo 'AQUAOPS_P1_PUBLIC_HOSTNAME=<hostname>' >> deploy/p1/.env.public
deploy/p1/scripts/p1.sh up
sudo systemctl start aquaops-p1.service
```

## 5. Checklist with expected output

| # | Check | Expected |
|---|---|---|
| 1 | `grep VERSION_ID /etc/os-release` | `VERSION_ID="24.04"` |
| 2 | `df -h /` | size about 97–99G (100 GB plan) |
| 3 | `echo ${SSH_CONNECTION%% *}` | equals the security group's /32 |
| 4 | Node → Security Group tab | only `aquaops-p1-ssh`; inbound 22 from one /32; outbound ALL |
| 5 | `setup-host.sh --check` | `[setup-host] admin=aquaops ssh_port=22 firewall=provider-sg security_group=aquaops-p1-ssh ssh_from=<ip>/32 ...`, `would ...` lines, no `ufw default`/`ufw allow` lines, exit 0, no `ERROR` |
| 6 | `setup-host.sh` | `inbound filtering is the provider security group 'aquaops-p1-ssh' only ...`; the non-loopback listener list shows only sshd on 22 (and nothing else); ends with `done. Next: ...`; no `effective sshd value ... is not` line |
| 7 | `sudo sshd -T \| grep -E '^(passwordauthentication\|permitrootlogin\|authenticationmethods\|allowusers)'` | `passwordauthentication no`, `permitrootlogin no`, `authenticationmethods publickey`, `allowusers aquaops` |
| 8 | `sudo ufw status` and the node's **Security Group** tab | `Status: inactive`; the node has exactly one group, `aquaops-p1-ssh` (inbound TCP 22 from one /32, outbound ALL) |
| 9 | `ssh root@<NODE_IP>` | `Permission denied (publickey)` |
| 10 | `sudo ss -Hltnup \| grep -vE ' (127\.\|\[::1\])'` | only sshd on `:22`; with no host firewall, anything else must be stopped or explained before going public |
| 11 | `init.sh` report in `/srv/aquaops-p1/state/reports/` | 105,408 events; public-role write checks `refused` |
| 12 | `p1.sh status` | every service healthy; `published host ports: none` |
| 13 | `p1.sh exposure` | `no host ports published` |
| 14 | From your machine: `for p in 22 5432 8501 9092 9644; do nc -vz -w 5 <NODE_IP> $p; done` | 22 succeeds; the other four time out or are refused |
| 15 | From another network (for example a phone hotspot): `nc -vz -w 5 <NODE_IP> 22` | times out |
| 16 | `systemctl list-timers 'aquaops-*'` | monitor (5 min) and backup (daily 02:15) timers listed |
| 17 | `https://<hostname>` | read-only banner and simulated-data banner; Incident centre has no review form |
| 18 | `deploy/p1/scripts/backup.sh` then one `restore.sh <dump> --confirm aquaops-public` rehearsal | backup manifest written; restored counts match |
| 19 | E2E account statement after 24 h | daily usage debit ≈ ₹112.80 before GST (₹4.70 × 24) |

Only after rows 1–18 pass may P1 be labelled **LIVE AND VERIFIED** (see
[DEPLOYMENT_ACCEPTANCE_CHECKLIST.md](DEPLOYMENT_ACCEPTANCE_CHECKLIST.md)).

## 6. Rollback

| Where it failed | Rollback |
|---|---|
| Before 4.5 | Nothing on the node matters yet. Delete the node to stop billing. |
| 4.5 locks you out of SSH | First check the security group (rule source = your current **My IP**). Then E2E **Access Console** → log in as `aquaops` with its password → `sudo rm /etc/ssh/sshd_config.d/10-aquaops.conf && sudo systemctl reload ssh`; fix, re-run `setup-host.sh`. |
| You want the host firewall back as a second layer | Re-run `setup-host.sh` without `AQUAOPS_FIREWALL_MODE` (default `ufw`) and with `AQUAOPS_SSH_ALLOW_CIDRS=<your IP>/32`. Keep the Access Console open in case your IP is not the one the node sees. |
| Security group attached wrongly (for example `default` added) | Node → **Security Group** tab → detach every group except `aquaops-p1-ssh`; then re-run checklist rows 10, 14 and 15. |
| Your public IP changed | Section 2, *Dynamic IP warning*. |
| Build or `init.sh` fails | `deploy/p1/scripts/p1.sh stop`; read `p1.sh logs <service>`; reseed with `init.sh --reset --confirm aquaops-public`. |
| Public site misbehaves | Take it dark: `docker stop aquaops-public-cloudflared-1` and set `AQUAOPS_P1_TUNNEL=0` in `.env.public` (data stay). |
| Bad new commit | `git checkout --detach <previous SHA> && deploy/p1/scripts/p1.sh build && deploy/p1/scripts/p1.sh up`. |
| Stop all spending | Copy backups off (`scp aquaops@<NODE_IP>:/srv/aquaops-p1/state/backups/* .`), `deploy/p1/scripts/teardown.sh --plan`, then in E2E **delete** the node (powering off keeps billing). Confirm no reserved IP, volume, snapshot or saved image remains. Delete the Cloudflare route, DNS record and tunnel. |

## 7. Cost and credits

* Hourly: ₹4.70 before GST, ₹5.55 with 18 % GST.
* Monthly: ₹3,422.00 (list) or ₹3,423.70 (console) before GST; ₹4,037.96 or ₹4,039.97 with GST.
* Infrastructure credits: "One infra credit is worth one unit of your account's currency before GST"
  ([Billing](https://docs.e2enetworks.com/myaccount/billing/)). ₹2,000 of credits run the node for
  about **425 hours (17.7 days)** if GST is not drawn from credits, or about **360 hours (15.0 days)**
  if it is. The docs do not say which; the first daily debit on the statement will.
* A launch needs a balance covering about 24 hours of the plan (₹112.80)
  ([Billing FAQ](https://docs.e2enetworks.com/myaccount/billing/faq/)).
* When credits run out, usage keeps being deducted and the balance goes negative; new launches are
  blocked; if dues are not paid within **5 days**, services are suspended, and a few days later they
  may be deprovisioned, with data unrecoverable
  ([Prepaid and postpaid accounts](https://docs.e2enetworks.com/myaccount/billing/concepts/prepaid-and-postpaid-accounts/)).
* AutoPay is optional per the docs (a low-balance alert "needs no card"); whether the console demands
  a payment method before the first launch is not stated in the docs.

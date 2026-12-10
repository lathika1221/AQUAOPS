# Deployment acceptance checklist

A target may be labelled **LIVE AND VERIFIED** in `docs/PROJECT_LEDGER.md` and the README only
after every applicable box below is ticked by the owner on the real environment, with the
evidence linked. Until then the labels stay PREPARED AND TESTED LOCALLY, READY FOR OWNER
CONFIGURATION, BLOCKED BY OWNER INPUT or NOT DEPLOYED. The P1 public demo has not been deployed.
The P2 SQS-first MVP is a separate AWS target and has already been deployed and accepted; see
[`P2_SQS_MVP.md`](P2_SQS_MVP.md).

**P1 status on 10 December 2026: public cloud hosting remains paused** pending the owner-approved
host and recurring-cost decision plus the required SSH, hostname and tunnel inputs. The local
demonstration evidence in [`reports/local-demo/`](../reports/local-demo/README.md) covers the same
stack on one local machine; it is **not** evidence for the P1 public-hosting checks below. The P2
SQS-first MVP has its own deployed acceptance evidence in [`P2_SQS_MVP.md`](P2_SQS_MVP.md).

## Before any deployment (repository)

- [ ] `main` is at the approved SHA and every applicable CI check on it passed
- [ ] No secret, credential, account id or real domain is committed (`git grep` for the hostname and account id returns nothing)
- [ ] The approved SHA, date and approver are written in the ledger

## P1 public demo

Owner inputs
- [ ] VM approved: provider, region, size and monthly cost ([DEPLOYMENT_COST_MODEL.md](DEPLOYMENT_COST_MODEL.md))
- [ ] SSH key and allowed source ranges provided; domain and hostname chosen; tunnel created by the owner

Host
- [ ] `setup-host.sh --check` passes; then `setup-host.sh` completes
- [ ] SSH: key-only, no root login, reachable only from the approved ranges (`sshd -T`; `ufw status` in `ufw` mode, or the provider security group as the node's only group in `provider-sg` mode)
- [ ] Unattended security upgrades enabled; Docker log rotation and journald limits active

Stack
- [ ] `init.sh` completed; its report shows 105,408 events and the public-role write checks `refused`
- [ ] A second `init.sh` skips the replay (no duplicate seed)
- [ ] `p1.sh status`: every service healthy, `published host ports: none`
- [ ] From outside the VM: ports 5432, 9092, 9644 and 8501 refused; 22 only from approved addresses
- [ ] `https://<hostname>` shows the read-only banner and the simulated-data banner; the Incident centre has no review form
- [ ] A backup runs (`backup.sh`), and a restore was rehearsed once (`restore.sh --confirm`) with matching counts
- [ ] The monitor timer and the backup timer are active (`systemctl list-timers 'aquaops-*'`)
- [ ] Rollback and teardown procedures read and understood ([P1_PUBLIC_DEPLOYMENT.md](P1_PUBLIC_DEPLOYMENT.md#10-rollback-and-teardown))
- [ ] First month's invoice compared with the estimate and recorded

## P2 AWS, per stage

The SQS-first MVP was deployed and accepted on 10 December 2026. Its verification record is
[`P2_SQS_MVP.md` section 8](P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026).
Polling is Disabled and the queues are empty. Do not reopen that deployment as part of P3.4 or
the P1 public-demo work.

For each additional stage 1–4 that is deployed:
- [ ] Stage 0 checklist complete ([P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md#stage-0-account-and-access-checklist-owner))
- [ ] Written approval of account, region, saved plan file and cost line, recorded in the ledger
- [ ] `terraform show <stage>.tfplan` reviewed: resource count matches the stage (81 / 87 / 87 / 104) or every difference explained
- [ ] `terraform apply <stage>.tfplan` (the saved plan, never a fresh apply)
- [ ] `tests/p2/cloud` for that stage passed, output saved in `reports/p2/cloud/`
- [ ] SNS email subscription confirmed; the budget exists
- [ ] Stage 5 protocol checks that apply to the stage recorded (duplicates, out-of-order, retries, poison message, DLQ, checkpoint recovery, replay)
- [ ] Cost Explorer figures for the window recorded beside the estimate two days later
- [ ] Teardown review run and read (`scripts/p2_teardown.sh` without `--apply-reviewed`) even if the stage stays up, so the teardown is known to work

After a teardown
- [ ] `--apply-reviewed DIR --yes` finished with exit code 0 (state empty, nothing tagged left)
- [ ] Manual snapshots and remaining log groups listed by the script handled
- [ ] Cost Explorer shows no accruing line two days later

## Claims that remain forbidden after deployment

- Production-scale capacity from the sandbox or demo measurements
- Real-world validation from synthetic data
- That local PySpark, Moto or PostgreSQL runs validate Glue, EMR, DMS or Redshift on AWS
- Any status label other than the five above

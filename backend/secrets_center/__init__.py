"""D-52 credential & certificate governance: read-only ledger, expiry alerts, metrics.

Public entry points:
  * ``backend.secrets_center.router.router`` — FastAPI router mounted under ``/secrets``.
  * ``backend.secrets_center.service`` — asset CRUD, read-only verification, access events.
  * ``backend.secrets_center.backfill`` — explicit, idempotent one-shot ledger backfill (service + CLI).
  * ``backend.secrets_center.expiry_scan.run_secret_expiry_scan`` — T-30/T-7/T-1 alert scan.
  * ``backend.secrets_center.metrics.get_secret_metric_samples`` — Prometheus samples.

P1 is a catalog only: it never stores, copies, decrypts or returns secret material.
"""

# WB Statistic monitoring

The stack runs Grafana, Prometheus, node-exporter, process-exporter, and
postgres-exporter. All listeners bind to `127.0.0.1` by default.

There is currently no active production host. Before deployment:

1. Copy `env.template` to `.env` and set fresh credentials.
2. Set `GRAFANA_ROOT_URL` to the new HTTPS monitoring URL.
3. Replace `monitor.example.com` in the Nginx templates with the real host.
4. Configure `FREE_BOT_METRICS_HOST` only if a separate bot server exists.
5. Run `docker compose config`, then `docker compose up -d`.

Prometheus retains 30 days of data. The Grafana datasource and dashboard are
provisioned automatically.

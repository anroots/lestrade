# lestrade Helm chart

Deploys [lestrade](https://github.com/anroots/lestrade), an Alertmanager webhook receiver that
asks HolmesGPT to investigate Alert Groups. HolmesGPT is **not** a dependency: install it with
its own chart.

```bash
helm install lestrade oci://ghcr.io/anroots/charts/lestrade -n monitoring -f values.yaml
```

## Values

| Key | Default | Notes |
|---|---|---|
| `config` | the full lestrade config | Rendered with `tpl` into `config.yaml`. `config.holmes.url` defaults to `http://holmes-holmes.<namespace>.svc.cluster.local`. |
| `secrets.existingSecret` | `""` | A Secret with keys `webhook-token`, `holmes-api-key`, `apprise-urls-<route>`. |
| `secrets.create` / `secrets.values` | `false` / `{}` | Let the chart create that Secret. Not together with `existingSecret`. |
| `holmesApiKey.existingSecret` / `.key` | `holmes-holmes-api-auth` / `apiKey` | HolmesGPT chart's API key Secret, mounted as `holmes-api-key`. `""` disables. |
| `replicaCount` | `1` | The queue and dedup window are in memory: more replicas cause duplicate Investigations. |
| `terminationGracePeriodSeconds` | `90` | Keep above `config.workers.shutdown_timeout` + 15. |
| `serviceMonitor.enabled` | `false` | Prometheus Operator ServiceMonitor. |
| `prometheusRule.enabled` | `false` | Prometheus Operator PrometheusRule, see below. |

Every Route in `config.routes` needs a Destination, from its `urls` or its
`apprise-urls-<route>` key in the Secret. Otherwise the pod exits with a configuration error.

## lestrade's own alerts

`prometheusRule.enabled=true` adds:

- `LestradeInvestigationsFailing`: more than 50% of Investigations failed over 30m.
- `LestradeNotificationsFailing`: any Destination failure in the last 15m.
- `LestradeQueueSaturated`: queue above 80% of `config.workers.queue_size` for 10m.

They carry the label `lestrade: self`. **Route them away from lestrade** in Alertmanager:
if lestrade is what is failing, they would otherwise loop back into it.

```yaml
route:
  routes:
    - matchers: ['lestrade="self"']
      receiver: email-ops     # anything that is not lestrade
```

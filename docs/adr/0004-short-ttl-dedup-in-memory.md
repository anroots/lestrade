# Short in-memory dedup window, not lestrade-owned alert state

Alertmanager owns deduplication, silencing and re-notification, and a re-notification after `repeat_interval` deserves a fresh Investigation. Alertmanager can still deliver the same notification more than once: on retries after a timeout or `503`, and across Alertmanager HA peers. lestrade therefore keeps an in-memory set of recently accepted Alert Groups, keyed by Route, status and the sorted Alert fingerprints, with a short TTL (5 minutes by default, `0` disables it). A Duplicate is acknowledged with `200` and dropped before it reaches the queue. A key is kept even when its Investigation fails, because the failure has already been reported through a Fallback Notice. The window must stay well below `repeat_interval`. Otherwise lestrade would start suppressing legitimate re-notifications and take over a job that belongs to Alertmanager. State is per process and lost on restart. That is acceptable because a restart costs at most one extra Investigation.

## Considered Options

- **No dedup at all**: rejected because HA Alertmanager pairs and retries would double the LLM cost and the messages.
- **Key on Alertmanager's `groupKey`**: rejected because a group whose Alert set changed (a new Alert joined) would wrongly count as a Duplicate.
- **Long window (30 minutes or more) to absorb flapping**: rejected because flapping is better fixed in the alert rule or in Alertmanager's timers, and a long window starts to hide genuine re-notifications.
- **Persistent store**: rejected because it adds state and a volume to a service that is otherwise stateless.

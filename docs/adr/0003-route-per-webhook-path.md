# Choose the Route from the webhook path, not from alert labels

Alertmanager already has a full routing tree: matchers, continue, inhibition, time intervals. lestrade does not repeat any of it. Each Route has a name and a list of Destinations. Alertmanager picks a Route by posting to `/webhook/<route>`, and a bare `/webhook` uses the Route named `default`. An unknown Route name gets `404`, so a typo in the Alertmanager config shows up as a delivery failure instead of being silently swallowed. A Route also carries settings that differ per audience, such as Resolved Mode, model and extra context. Everything about which alert goes where therefore lives in one place, the Alertmanager config. The cost is one Alertmanager receiver per Route.

## Considered Options

- **Single Destination list for everything**: rejected because chat and on-call audiences want different Destinations and different treatment of resolved Alert Groups.
- **Label matchers inside lestrade**: rejected because it duplicates Alertmanager's routing and splits routing decisions across two configs.

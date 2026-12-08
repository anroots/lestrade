# Acknowledge webhooks at once and investigate in a bounded thread pool

An Investigation takes from tens of seconds to many minutes. Alertmanager treats a slow or failed webhook as a delivery failure and retries it, so a receiver that holds the request open for the length of an Investigation gets duplicate Alert Groups and burns LLM budget twice. lestrade therefore validates the payload, returns `202 Accepted`, and puts the work on an in-process queue served by a fixed number of worker threads. When the queue is full it returns `503`, and Alertmanager's own retry becomes the backpressure. The code stays synchronous: plain threads and blocking HTTP clients, no asyncio. The pool caps concurrent Holmes calls, because a Holmes instance usually sits in front of a single model that slows down sharply under parallel load. The cost is that queued work lives only in memory. A crash loses it, and a graceful shutdown drains it only up to a timeout. Because the queue, the dedup memory and the metrics belong to one process, lestrade runs as a single gunicorn worker process and serves HTTP with threads.

## Considered Options

- **Hold the request open until the Report is sent**: rejected because Alertmanager's timeouts and retries turn every slow Investigation into duplicates.
- **asyncio (aiohttp / Quart)**: rejected because Flask and Apprise are synchronous and a thread pool gives the same concurrency with simpler code.
- **External queue (Redis, NATS)**: rejected because the extra moving part buys durability that Alertmanager's re-notification already provides well enough.
- **Unbounded task per Alert Group**: rejected because a burst of alerts would fan out into an unbounded number of parallel Holmes calls.

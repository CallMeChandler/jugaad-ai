# Synthetic Stripe test-mode events

Hand-written, Stripe-shaped **test-mode** events (`livemode: false`) for webhook replay
tests (`services/api/tests/test_billing.py`, `scripts/billing_replay.py`). They are not
captured from a real account and contain no personal data. The subscription state the
webhook handler reconciles against is served by a fake Stripe transport in the tests,
so replay never touches the network.

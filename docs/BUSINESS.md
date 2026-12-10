# Product positioning and commercial plan

## Competitor baseline

Official Parakeet AI landing page checked 8 Dec 2026 advertises live coding help using speech and screen content, transcription, generated answers, automatic questions, document references, session notes and mock interviews. It also markets invisibility; those are vendor claims, not independent verification. Jugaad AI intentionally does not implement monitoring evasion or market covert assistance. Build original UX and code, no copied assets. Keep focus on interview practice and authorized AI-enabled technical calls rather than copying adjacent resume/headshot products.

Differentiators: evidence-grounded personalized responses, explainable coding and sandbox verification, role-focused mock interviews, Linux support when validated, accent-aware tests, low-latency feedback, transparent cost and privacy, provider flexibility and robust recovery.

## Commercial packaging (hypotheses, not final prices)

| Plan | Illustrative allowance | Features |
|---|---|---|
| Free | 30 practice minutes/month | Text/mic practice, one profile, basic review |
| Pro | 300 AI minutes/month | More practice, authorized live, coding/vision, knowledge, reports |
| Power | 900 AI minutes/month | Larger quota, stronger model credits, extra documents, advanced drills |

Consider India-localized pricing and international pricing only after measuring actual costs and validating payment provider availability. No unlimited AI plans in alpha. Charge by metered minutes/credits with transparent definitions, show remaining quota and alert before depletion. BYOK optional later, separate subscription/platform fees explained. Offer clear cancellation/refunds per jurisdiction and trial policy. Do not imply prices are competitor-verified or production-ready.

## Unit economics

Per session variable cost = sum of (audio seconds per stream × STT price per second) + (input tokens × price per token) + (output tokens × price per token) + vision charges + embeddings + sandbox compute + attributable infrastructure. Two simultaneous audio sources may cost more than one. Use actual provider usage metrics and current price sheets, not estimates embedded in source. Track p50/p95 cost per active minute and per session. For target gross margin g, minimum net revenue per unit = unit variable cost / (1-g), excluding other fixed costs. Example: if session variable cost is ₹20 and desired gross margin is 70%, required net revenue ≈ ₹66.67; hypothetical only, not a provider quote. Account for payment fees, taxes, support and refunds separately.

Cost controls: bounded context, summary + retrieval, fast model by default, explicit screenshot submission, no unnecessary STT streams, idle timeout, quotas, budget reservation, limited retries and provider circuit breaker. Evaluate model quality before cheaper routing. Do not silently route to a provider not approved by user settings.

## Launch sequence

Private alpha with synthetic fixtures and consenting testers → measure quality, latency and spend → Linux beta plus native hardware testing for other OSes → commercial staging and test billing → legal/security review and signed packages → controlled release. Distribution via original website and signed installers. Verify name/domain/trademark and open-source/commercial license obligations before branding launch. Track activation (first completed practice), repeated practice, subscription conversion, cost per active minute, cancellations, support tickets and reliability. Do not fabricate benchmarks or testimonials.

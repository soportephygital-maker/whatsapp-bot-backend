# Phygital Connect 8.3 — supervisor preview
Separate development branch; do not deploy to production before security review.
- PHYGITAL_AGENT_ENABLED=1 enables read-only checks every 300 seconds (default off).
- OPENAI_API_KEY and PHYGITAL_AGENT_MODEL enable manual AI diagnosis; store only as environment secrets.
- The primary admin account alone can open the dashboard and call its data endpoints.
- In-memory history resets on restart; one process only. Poll records are not delivery confirmation.
- Tree tests are structural and synthetic command checks, not full conversational replay.
- No WhatsApp sends, number configuration, customer message access, automatic patches or APK changes in this increment.
- Use isolated staging with synthetic data and run pytest before approval. Rotate hardcoded existing credentials and remove bootstrap password resets before exposing new admin features.

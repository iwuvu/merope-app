"""Chain-of-Command router (CLAUDE.md §0.3): Tier 1 API/CLI -> Tier 2 MCP -> Tier 3 AX/DOM -> Tier 4 vision.

- skill.py     load/validate/render *.skill.yaml (protocol/skill.schema.json)
- gate.py      O-H-V-A-C optical-logical truth gate around every GUI step
- router.py    the waterfall, safety gates, idempotency, escalation events
- promotion.py automatic skill promotion (Tier 3/4 run twice -> propose Tier 1/2 route)
"""

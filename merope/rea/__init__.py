"""Record -> Prune -> Abstract (CLAUDE.md §0.7, Hermes pattern).

The Motor daemon records a demonstration (record.start/record.stop) as JSONL events with AX element-under-point
and cropped keyframes. This package turns that raw trace into a tiered *.skill.yaml:

- trace.py     load + normalise the recorder JSONL
- prune.py     Redundancy Elimination: dead time, wandering/undone clicks, mouse noise, typo corrections
- abstract.py  Abstraction: anchor to AX landmarks, prefer set_value/hotkeys, parameterise literals,
               insert O-H-V-A-C gates, attach Tier 1/2 shortcuts found by discovery
- stack.py     stack custom steps / conditional branches onto an existing skill
"""

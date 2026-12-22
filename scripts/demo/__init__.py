"""The invented world behind ``scripts/demo_stack.py``.

``steps`` is the language a scripted turn is written in, ``world`` the person's Spaces, notes and jobs, ``turns`` the
conversations, ``seed`` writes them all through Oni's real stores, and ``fakes`` stands in for the engines, the plan's
limits and iMessage. Nothing here imports ``oni`` before ``configure`` has pointed it at a temporary folder.
"""

# 0018. Oni writes its own skills

Accepted 2026-12-28. Mohit: "i want to make oni be able to learn anything, generate skills, and remember skills", and "stuff that works one
time, so it doesnt forget the next." Every conversation starts without memory of how the last job was done, so Oni wrote the same script twice.

A skill is a Note in `Life/What Works/Skills`: when to use it, the steps, the check, the known problems, a script if there is one. Oni saves it
the first time a job works, and on request ("learn how to ..."). The instructions carry one line per skill; the text is read when a job matches.
A skill that fails is corrected under the same name, and the older text is kept.

Considered:

- **The skill files of Claude Code.** Loaded by the CLI, so Codex would not have them, and the list would change in the middle of a session.
- **Only a pass afterwards that writes the skills.** No waiting, but it does not know what a call returned, and Mohit hears nothing. It is the
  safety net now, for what Oni forgot.
- **Asking before each one.** Mohit does not want to be asked. He is told in one line.

A skill outlives its conversation, so a planted one would be worse than a planted message. Once outside text was read, also by the researcher,
`save_skill` waits for one click, and the card shows scripts whole. The shell and the file tools cannot write in the folder. Text about keys or
getting past approvals is refused. The gate reads no skills, so none can give a permission. What Stage read on a screen does not ask, as
everywhere (plan "spaces", decision 19).

The cost: about 30 tokens per listed skill, read from the cache, at most sixty; three more tools in every session; about 4 seconds once, when
a job is saved. Scripts are laid out as files when a skill is opened, so they are run and not typed again.

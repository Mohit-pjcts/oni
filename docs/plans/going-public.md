# Going public: the options

The repository is private. Its current files were cleaned of real people, courses, places and numbers on 22 December 2026. Its
**history was not**: earlier commits still hold some of those details, some commit messages may too, and every commit carries a
personal email address as its author. Anyone who can open a public repository can read all of that.

`CLAUDE.md` says that pushed history is never rewritten. So these are the choices, and they are Mohit's.

| Option | What a visitor sees | What it costs |
|---|---|---|
| **A. Stay private** | Nothing | Nothing to do. People can be invited one by one, and they see the whole history |
| **B. A new public repository with one clean first commit** | The current files, and no history | The commit-by-commit story is lost to visitors. There are two repositories, or this one is archived and work goes on in the new one |
| **C. Make this one public as it is** | Everything, old details included | Cannot be undone: copies may exist within minutes. Not advised |
| **D. Rewrite the history, then publish** | A cleaned history | Breaks the rule above, and every clone. A missed detail is public for good, and GitHub may keep serving old commits by their id until its support removes them |

**Recommendation: A for now, and B when there is a reason to publish.** The working log already tells the story that the commits
would tell. With B, the simplest way is to go on working in the new repository and archive this one, so nothing has to be copied twice.

## Before B

1. Read every file once more, as a stranger would. Search for names, numbers, addresses and home folders.
2. Decide about what is left on purpose: Mohit's first name and GitHub name, a full name in the Mac app's identifier, the voice ids
   that are used as defaults, the time zone, and the plans Mohit pays for. Changing the identifier makes macOS ask for its permissions again.
3. Decide how much of `docs/STEPS.md` and `docs/PLAN.md` to publish. They are honest, long and personal in tone.
4. Decide on a licence. Without one, others may look but not use the code, and nobody can really contribute.
5. Read the current terms for using a Claude plan this way ([ADR 0006](../adr/0006-agent-sdk-on-subscription-replaces-langgraph.md)). A public repository makes the use visible.
6. Set the commit email to GitHub's `noreply` address **before** the first commit.
7. Make the first commit from an export of the files (`git archive`), not from a clone, so that no history comes along.
8. Run a secret scan on the new repository, then turn on secret scanning, push protection and private vulnerability reporting.
9. Add the description, the topics and `docs/img/social-preview.png` in GitHub's settings.

## Also worth a look

Version 1, `Mohit-pjcts/assistant`, is already public. It has not been checked for personal details as part of this work.

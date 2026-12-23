# 0014. Oni writes a short list of its own rules

Accepted 2026-12-23.

Mohit asked for an Oni that improves itself, without getting costly and without getting dumber. Oni now adds up to twelve short rules
to its own instructions. They come from Mohit's corrections, which the memory pass already rereads on Haiku, and from repeated
mistakes, which plain code counts. No model runs only for this.

A rule in the instructions outlives the conversation it came from, so an injected one would be worse than an injected message. The
memory pass skips every conversation that outside text reached, code refuses rules about approvals, trust and keys, and the gate
does not read them at all. Oni cannot change its own code this way; that stays with Mohit.

A session keeps the rules it began with. A changed instruction would make the whole conversation be read again at full price, and the
correction is already in that conversation. Rules are never overwritten, so each one can be traced and undone.

# 0014. Oni writes a short list of its own rules

Accepted 2026-12-23. Amended the same day: forty rules, sites kept apart, and learning after outside text.

Mohit asked for an Oni that improves itself, without getting costly and without getting dumber. Oni now adds up to forty short rules
to its own instructions. They come from Mohit's corrections, which the memory pass already rereads on Haiku, and from repeated
mistakes, which plain code counts. No model runs only for this.

A rule in the instructions outlives the conversation it came from, so an injected one would be worse than an injected message. The
memory pass sees only Mohit's own words once outside text has reached a conversation, because Oni's replies may repeat it. Code
refuses rules about approvals, trust and keys, and the gate does not read them at all. Changing code is another matter: ADR 0015.

Forty rules are about 1,000 tokens, read from the cache at a tenth of the price. A site that never opens for the web reader is not
one of them: the reader is told at the moment it tries that site, so hundreds can be known at no cost. It is tried again after a week.

A session keeps the rules it began with. A changed instruction would make the whole conversation be read again at full price, and the
correction is already in that conversation. Rules are never overwritten, so each one can be traced and undone.

# First compact load stopped before any replay

The first ZN attempt with [the frozen compact binaries](compact.md)
passed the initial check at 66% reported free memory. During the
30-second hold the reading fell to 51%. At the first model load
it was 53%, then 45% on return. System swap-outs rose from 2,404,921
to 2,475,745, an increase of 70,824 pages. The [journal](admission/result.json)
ends on that load. No N load, parent restore or decode. These are
system counters. They cannot identify which process caused the change.

Keep the stop. Use the same binaries in a fresh directory, starting
from the very first load. For the two-load N experiments require at
least 60% free throughout the final 60 seconds of preflight and all
30 seconds of the hold before the first load. The original memory,
power, storage, load, second-load and zero swap growth checks stay
in force. The orders, parents, counts and thresholds remain unchanged.
Do not score the stop, splice samples together or repeat any completed
order. A later finish cannot change the first attempt's outcome.

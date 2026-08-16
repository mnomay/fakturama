# Screenshots

A live `python -m fakturama_itc run ...` writes numbered captures here:

| Pattern | Meaning |
| --- | --- |
| `NN_<step>_before.png` | UI immediately before a mutation |
| `NN_<step>_after.png` | UI immediately after, used for re-observation |
| `address_list.png` | Select the address dialog (exact Debtor match) |
| `documents_order.png` | Data → Documents after Order save |
| `documents_final.png` | Invoice + open Order verification |
| `stopped.png` | Last frame if the agent halted for manual review |

Coordinates are never stored. Each click is recomputed from the current accessibility tree or from OCR of that screenshot.

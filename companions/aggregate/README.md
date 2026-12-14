# Aggregate reproducibility artifact candidate

These files support inspection of the five validated dataset profiles and regeneration of the figures from aggregate inputs. They preserve the frozen normalization and the D08 identification bounds. Use the manuscript tables and captions for interpretation. The scalability table labels the reported timeout for the bounded discovery run separately from the verified imported receipts.

The PDFs embed DejaVu Sans subsets. See [font notice](FONT-NOTICE.txt).

Run `python3 -B scripts/plot.py` from this artifact with Python 3, local librsvg and Cairo shared libraries, and Poppler's `pdftoppm`. Re-rendering writes SVG, vector PDF and PNG in `figures/`. Use the included figures for byte-level comparison. PDF metadata can vary by rendering environment.

The public candidate omits private inputs and source-dependent execution scripts. It supports figure reproduction and aggregate auditing. Full experimental replay requires the exact source graphs, sealed populations, exported references and provenance under separately approved access. There is no public repository, persistent identifier or access commitment at this stage.

# Bilingual site and wheel qualification

English · [简体中文](../zh-CN/delivery/site-and-wheel.md)

The English and Chinese guides describe the same graph, job, experiment and candidate-check interfaces. The module map enumerates the 15 packages and four allowed cycle edges. Historical implementation evidence remains bound to its original revision.

The local qualification builds twice from the committed source, compares wheel bytes, and runs the registered Linux groups against that single installed wheel. The external qualification bundle records the exact commit, digest, group outcomes and collection coverage. [Verification procedure](../architecture/testing.md)

The source governance and architecture suites passed all 79 cases. The strict build rendered 87 page pairs with both home pages in their selected language. The local link audit checked pages, assets and fragments. The terminology check found no glossary violations. These site checks precede the installed-wheel run.

## Installed-wheel fixture correction

At `802b8ac0` the two builds matched, but six tests failed across three Linux groups. Collection covered all 3,848 nodes exactly once. Two tests exposed the parent environment's optional SDK to an isolated child. Four launcher cases linked to a copied virtual-environment binary that could not locate its standard library under an alias. The corrected fixtures expose only the Ergora package to the child and link launcher aliases to the base Python executable. All 13 affected cases passed against the installed package and from source. The final qualification bundle records the complete rerun against the corrected commit.

The CI launcher disables pytest's checkout cache during wheel verification. All 71 launcher tests passed.

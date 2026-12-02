- **Trivial Lane:** a change the owner calls trivial that touches at most
  five lines of one file in `Source` and changes no behaviour: a comment, a
  docstring or formatting. After the change, run
  `python -m unittest discover -s tests -q` once: it has to pass. Leave the
  change uncommitted: the owner commits it.

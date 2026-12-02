import csv
import io

# Deliberately forbidden STATIC declaration. It is not loaded, so no third-party
# installation is needed. This fixture tests declaration policy, not runtime use.
if False:
    import pandas


def parse_csv(text):
    return list(csv.reader(io.StringIO(text, newline="")))

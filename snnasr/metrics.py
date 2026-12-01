import re
import unicodedata


def words(text):
    text = unicodedata.normalize("NFKC", text).upper().replace("’", "'")
    return re.findall(r"[A-Z0-9]+(?:'[A-Z0-9]+)*", text)


def distance(reference, result):
    previous = list(range(len(result) + 1))
    for index, expected in enumerate(reference, 1):
        row = [index]
        for column, actual in enumerate(result, 1):
            row.append(min(row[-1] + 1, previous[column] + 1,
                           previous[column - 1] + (expected != actual)))
        previous = row
    return previous[-1]


def error_counts(reference, hypothesis):
    ref, hyp = words(reference), words(hypothesis)
    ref_letters, hyp_letters = "".join(ref), "".join(hyp)
    return distance(ref, hyp), len(ref), distance(ref_letters, hyp_letters), len(ref_letters)


from nimbus.agent.retrieval import split_chunks, lexical_score


def test_split_chunks_short_text():
    assert split_chunks("hello") == ["hello"]


def test_split_chunks_overlap():
    text = "a" * 2000
    chunks = split_chunks(text, size=500, overlap=50)
    assert len(chunks) > 1
    assert chunks[0][-50:] == chunks[1][:50]


def test_empty_text():
    assert split_chunks("   ") == []


def test_overlap_must_be_smaller_than_chunk():
    try:
        split_chunks("hello", size=10, overlap=10)
        assert False
    except ValueError:
        pass


def test_lexical_score():
    assert lexical_score("linux instructions", "Linux client instructions") == 1.0
    assert lexical_score("unrelated word", "Linux client") == 0.0

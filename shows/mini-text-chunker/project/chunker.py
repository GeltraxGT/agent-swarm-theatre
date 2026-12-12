"""Mini text chunker (first pass)."""


def chunk_text(text, max_chars, overlap=0):
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1")
    if overlap < 0:
        raise ValueError("overlap must not be negative")
    if not text or not text.split():
        return []
    words = text.split()
    chunks = []
    index = 0
    previous = []
    while index < len(words):
        if len(words[index]) > max_chars:
            # A single over-long word is always its own chunk, even
            # when overlap is requested.
            previous = [words[index]]
            chunks.append(words[index])
            index += 1
            continue
        repeated = previous[-overlap:] if overlap else []
        # Drop the earliest repeated words until the repeated words plus
        # the next new word fit; every chunk gets >= 1 new word.
        while repeated and len(" ".join(repeated + [words[index]])) > max_chars:
            repeated = repeated[1:]
        chunk_words = repeated + [words[index]]
        index += 1
        while (index < len(words)
               and len(" ".join(chunk_words + [words[index]])) <= max_chars):
            chunk_words.append(words[index])
            index += 1
        chunks.append(" ".join(chunk_words))
        previous = chunk_words
    return chunks

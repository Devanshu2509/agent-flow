# 6. Search documents with pgvector in the same Postgres

Date: 2026-12-26
Status: Accepted

## Context

Agents need to look things up in a company's own articles. Each tenant may only ever see its own,
and the search has to find passages that answer a question, not only exact words.

## Decision

- Articles are split into chunks of up to 800 characters, at paragraph breaks where possible.
  Each chunk is stored with its embedding in `chunks`, next to the rest of our data.
- Search measures the cosine distance from the question to every chunk the tenant has.
- The tenant comes from the run, never from the model's arguments.
- We don't use the HNSW index for this. It picks neighbours first and Postgres filters by tenant
  after. With 150 chunks of a big tenant in the way, it missed a small tenant's only article in
  15 of 15 tries with word vectors, even with `hnsw.iterative_scan` on. Exact search never did.
- Every chunk stores which embedder made it, and search ignores the others. Vectors from two
  embedders can't be compared, and mixing them gives wrong results without any error.
- The default embedder counts shared words. It's free and needs no key, but doesn't understand
  meaning. `AGENTFLOW_EMBEDDINGS=openai` switches to `text-embedding-3-small`.

## Consequences

- One database to run and back up, and an article changes together with its chunks.
- Switching embedders means loading every article again.
- Search time grows with the tenant's own articles: 3ms for 500 chunks and 18ms for 5,000,
  measured on a laptop. A tenant far beyond that needs its own partition and index.
- The HNSW index from the first migration is unused for now, and makes inserts a bit slower.
- Embedding costs aren't tracked yet, unlike model calls.

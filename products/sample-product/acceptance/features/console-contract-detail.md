# console-contract-detail

A sample user opens an authorized test environment and operates a sample item.

## 中身

- `console-contract-detail-open`: the entry screen opens.
- `console-contract-detail-valid`: a valid operation produces the expected saved state.
- `console-contract-detail-invalid`: invalid or unauthorized input produces a clear error without changing state.

## 行き方（利用者の目線）

Use the entry URL and navigation defined by the local product pack.

## 動かし方

前提:

Run the environment doctor, provision fictional test data, open an isolated browser session,
and check the acceptance criteria against the current specification. Record the observed result
and evidence for each criterion. Do not infer selectors or expected text from this template.

## 注意

Configure the application's selectors, URLs and state transitions locally. Never change shared or production data.

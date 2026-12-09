// One clang-tidy finding on purpose (modernize-use-nullptr), which the
// lint_labels test expects to fail the clang_tidy test.
int * lhr_lint_case() { return 0; }

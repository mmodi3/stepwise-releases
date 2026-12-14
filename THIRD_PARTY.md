# Third-party packages

Made by `uv run scripts/third_party.py`. The packages below ship inside the app. Their full license
texts are in `THIRD_PARTY_LICENSES.txt` beside the built app.

All are permissive (clr-loader is MIT). pyright and TypeScript are the language servers of the
editor. They run as programs of their own, unchanged.

The app also contains Python itself (PSF license), compiled with Nuitka (Apache-2.0, build only).
It starts, but does not contain, Claude Code, Git and the WebView2 runtime.

| Package | Version | License | From |
|---|---|---|---|
| @codemirror/autocomplete | 6.20.4 | MIT | npm |
| @codemirror/commands | 6.11.2 | MIT | npm |
| @codemirror/lang-angular | 0.1.4 | MIT | npm |
| @codemirror/lang-cpp | 6.0.3 | MIT | npm |
| @codemirror/lang-css | 6.3.1 | MIT | npm |
| @codemirror/lang-go | 6.0.1 | MIT | npm |
| @codemirror/lang-html | 6.4.12 | MIT | npm |
| @codemirror/lang-java | 6.0.2 | MIT | npm |
| @codemirror/lang-javascript | 6.2.5 | MIT | npm |
| @codemirror/lang-jinja | 6.0.1 | MIT | npm |
| @codemirror/lang-json | 6.0.2 | MIT | npm |
| @codemirror/lang-less | 6.0.2 | MIT | npm |
| @codemirror/lang-liquid | 6.3.4 | MIT | npm |
| @codemirror/lang-markdown | 6.5.3 | MIT | npm |
| @codemirror/lang-php | 6.0.2 | MIT | npm |
| @codemirror/lang-python | 6.2.1 | MIT | npm |
| @codemirror/lang-rust | 6.0.2 | MIT | npm |
| @codemirror/lang-sass | 6.0.2 | MIT | npm |
| @codemirror/lang-sql | 6.10.0 | MIT | npm |
| @codemirror/lang-vue | 0.1.3 | MIT | npm |
| @codemirror/lang-wast | 6.0.2 | MIT | npm |
| @codemirror/lang-xml | 6.1.0 | MIT | npm |
| @codemirror/lang-yaml | 6.1.3 | MIT | npm |
| @codemirror/language | 6.13.1 | MIT | npm |
| @codemirror/language-data | 6.5.2 | MIT | npm |
| @codemirror/legacy-modes | 6.5.5 | MIT | npm |
| @codemirror/lint | 6.9.8 | MIT | npm |
| @codemirror/lsp-client | 6.3.1 | MIT | npm |
| @codemirror/merge | 6.13.0 | MIT | npm |
| @codemirror/search | 6.7.3 | MIT | npm |
| @codemirror/state | 6.7.6 | MIT | npm |
| @codemirror/streamparser | 6.0.0 | MIT | npm |
| @codemirror/view | 6.44.2 | MIT | npm |
| @dagrejs/dagre | 3.1.4 | MIT | npm |
| @dagrejs/graphlib | 4.0.8 | MIT | npm |
| @lezer/common | 1.5.7 | MIT | npm |
| @lezer/cpp | 1.1.6 | MIT | npm |
| @lezer/css | 1.3.9 | MIT | npm |
| @lezer/go | 1.0.1 | MIT | npm |
| @lezer/highlight | 1.2.5 | MIT | npm |
| @lezer/html | 1.3.13 | MIT | npm |
| @lezer/java | 1.2.1 | MIT | npm |
| @lezer/javascript | 1.5.7 | MIT | npm |
| @lezer/json | 1.0.3 | MIT | npm |
| @lezer/lr | 1.4.13 | MIT | npm |
| @lezer/markdown | 1.8.3 | MIT | npm |
| @lezer/php | 1.0.6 | MIT | npm |
| @lezer/python | 1.1.20 | MIT | npm |
| @lezer/rust | 1.0.3 | MIT | npm |
| @lezer/sass | 1.1.0 | MIT | npm |
| @lezer/xml | 1.0.6 | MIT | npm |
| @lezer/yaml | 1.0.4 | MIT | npm |
| @marijn/find-cluster-break | 1.0.4 | MIT | npm |
| @types/d3-color | 3.1.3 | MIT | npm |
| @types/d3-drag | 3.0.7 | MIT | npm |
| @types/d3-interpolate | 3.0.4 | MIT | npm |
| @types/d3-selection | 3.0.13 | MIT | npm |
| @types/d3-transition | 3.0.9 | MIT | npm |
| @types/d3-zoom | 3.0.9 | MIT | npm |
| @typescript/typescript-win32-x64 | 7.0.2 | Apache-2.0 | npm |
| @xyflow/react | 13.0.3 | MIT | npm |
| @xyflow/system | 1.0.1 | MIT | npm |
| annotated-doc | 0.0.7 | MIT | PyPI |
| annotated-types | 0.8.0 | MIT | PyPI |
| anyio | 4.16.0 | MIT | PyPI |
| bottle | 0.13.5 | MIT | PyPI |
| cffi | 2.1.1 | MIT-0 | PyPI |
| classcat | 5.0.5 | MIT | npm |
| click | 8.5.1 | BSD-3-Clause | PyPI |
| clr-loader | 0.3.1 | see its text | PyPI |
| crelt | 1.0.7 | MIT | npm |
| d3-color | 3.1.1 | ISC | npm |
| d3-dispatch | 3.0.2 | ISC | npm |
| d3-drag | 3.0.1 | ISC | npm |
| d3-ease | 3.0.2 | BSD-3-Clause | npm |
| d3-interpolate | 3.0.2 | ISC | npm |
| d3-selection | 3.0.1 | ISC | npm |
| d3-timer | 3.0.2 | ISC | npm |
| d3-transition | 3.0.2 | ISC | npm |
| d3-zoom | 3.0.1 | ISC | npm |
| fastapi | 0.165.0 | MIT | PyPI |
| h11 | 0.16.0 | MIT | PyPI |
| idna | 3.20 | BSD-3-Clause | PyPI |
| marked | 15.0.12 | MIT | npm |
| opentelemetry-api | 1.45.3 | Apache-2.0 | PyPI |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | PyPI |
| proxy-tools | 0.1.0 | MIT | PyPI |
| pycparser | 3.12 | BSD-3-Clause | PyPI |
| pydantic | 2.14.4 | MIT | PyPI |
| pydantic-core | 2.50.5 | MIT | PyPI |
| pyright | 1.1.414 | MIT | npm |
| pythonnet | 3.2.1 | MIT | PyPI |
| pywebview | 6.2.1 | BSD License | PyPI |
| react | 19.3.1 | MIT | npm |
| react-compiler-runtime | 1.0.0 | MIT | npm |
| react-dom | 19.3.1 | MIT | npm |
| scheduler | 0.28.0 | MIT | npm |
| starlette | 1.10.0 | BSD-3-Clause | PyPI |
| style-mod | 4.1.5 | MIT | npm |
| typescript | 7.0.2 | Apache-2.0 | npm |
| typing-extensions | 4.16.0 | PSF-2.0 | PyPI |
| typing-inspection | 0.4.5 | MIT | PyPI |
| uvicorn | 0.55.0 | BSD-3-Clause | PyPI |
| vscode-jsonrpc | 10.0.2 | MIT | npm |
| vscode-languageserver-protocol | 3.18.7 | MIT | npm |
| vscode-languageserver-types | 3.18.6 | MIT | npm |
| w3c-keyname | 2.2.8 | MIT | npm |
| websockets | 17.4 | BSD-3-Clause | PyPI |
| zustand | 5.1.0 | MIT | npm |

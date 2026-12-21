#!/bin/bash
# Use the desktop's vetted, offline math runtime for both Mac and Android.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p web/phone/math/{fonts,stix}
cp ../static/lib/fonts/stix/{math.css,regular.woff2,italic.woff2,bold.woff2,bold-italic.woff2} web/phone/math/stix/
cp ../static/lib/katex/katex.min.{js,css} web/phone/math/
cp ../static/lib/katex/fonts/*.woff2 web/phone/math/fonts/
python3 - <<'PY'
from pathlib import Path
src = Path('../static/js/editor.js').read_text(encoding='utf-8')
start = src.index('function createMathMLSymbol(')
end = src.index('function transformExamZhParenForPreview(', start)
symbols = src[start:end]
assert 'registerSchoolMathSymbols(katex)' in symbols and 'registerParallelogramSymbol(katex)' in symbols
with Path('web/phone/math/katex.min.js').open('a', encoding='utf-8') as output:
    output.write('\n;(function(){\n' + symbols + '\n})();\n')
PY

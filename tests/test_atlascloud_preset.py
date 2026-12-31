"""Atlas Cloud is selectable for text tasks and keeps its own saved prefix."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_atlascloud_presets_and_prefix_parsing():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for isolated model-selector execution")
    source = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    start = source.index("        const BAILIAN_MODEL_PRESETS_BY_TASK")
    end = source.index("        // 挂载辅助方法到全局", start)
    script = r"""
const assert = require('node:assert/strict');
globalThis.localStorage={getItem:()=>null,setItem:()=>{throw Error('unexpected settings write')}};
globalThis.window={};
const elements=new Map();
globalThis.document={getElementById:id=>elements.get(id)||null};
globalThis.fetch=()=>{throw Error('unexpected network')};
globalThis.MathBankSafe={escapeAttribute:value=>String(value),escapeText:value=>String(value)};
""" + source[start:end] + r"""
const current='deepseek-ai/deepseek-v4.1-flash';
for(const task of ['solve','parse','classify','draw']) {
  assert.ok(getModelListForProvider('atlascloud',task).includes(current));
}
const parsed=parseModelConfig('ATLASCLOUD/'+current,'deepseek','deepseek-flash');
assert.equal(parsed.provider,'atlascloud');
assert.equal(parsed.model,current);
const container={innerHTML:''};
elements.set('solveModelValueContainer',container);
elements.set('solveModelProvider',{value:'atlascloud',getAttribute:()=>'AI 解题模型供应商'});
window.onModelProviderChange('solve');
assert.ok(container.innerHTML.includes('value="'+current+'" selected'));
"""
    result = subprocess.run([node, "-e", "eval(require('node:fs').readFileSync(0,'utf8'))"],
        input=script, cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr

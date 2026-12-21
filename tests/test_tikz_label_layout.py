import os
from pathlib import Path

import pytest


SOURCE = r"""
\begin{tikzpicture}
\coordinate (B) at (2,-1);
\draw (0,1) -- (3,-2);
\node[below right,inner sep=3pt] at (B) {$B$};
\end{tikzpicture}
"""


@pytest.mark.skipif(os.getenv("MATHBANK_TEST_TIKZ_NATIVE") != "1", reason="requires native XeLaTeX")
def test_compiled_label_collision_and_verified_auto_placement(client, request):
    import main

    uploads = Path(main.UPLOAD_DIR)
    before = set(uploads.glob("tikz_*.png"))
    headers = {"X-Local-Token": main.LOCAL_TOKEN}
    data = {"tikz_code": SOURCE, "review_labels": "true"}
    original = client.post("/api/render_tikz", data=data, headers=headers)
    assert original.status_code == 200, original.text
    original_file = uploads / Path(original.json()["image_path"]).name
    request.addfinalizer(lambda: original_file.unlink(missing_ok=True))
    assert original.json()["label_collisions"] == ["B"]
    assert "tikz_code" not in original.json()

    fixed = client.post("/api/render_tikz", data={**data, "adjust_labels": "true"}, headers=headers)
    assert fixed.status_code == 200, fixed.text
    result = fixed.json()
    final_file = uploads / Path(result["image_path"]).name
    request.addfinalizer(lambda: final_file.unlink(missing_ok=True))
    assert "label_collisions" not in result
    assert r"\coordinate (B) at (2,-1);" in result["tikz_code"]
    assert r"\draw (0,1) -- (3,-2);" in result["tikz_code"]
    assert "xshift=" in result["tikz_code"]
    assert final_file.is_file()
    assert set(uploads.glob("tikz_*.png")) - before == {original_file, final_file}

"""Tests for generated AWM server code safety checks."""
from __future__ import annotations

import ast
import textwrap

import pytest

from agentfly.awm.server_pool import (
    _generate_server_code,
    _inject_future_annotations_import,
    _validate_generated_server_code,
)


def test_inject_future_import_after_shebang_and_docstring():
    code = textwrap.dedent(
        """\
        #!/usr/bin/env python3
        \"\"\"module doc\"\"\"
        import os
        """
    )
    updated = _inject_future_annotations_import(code)
    lines = updated.splitlines()
    assert lines[0] == "#!/usr/bin/env python3"
    assert lines[1] == '"""module doc"""'
    assert lines[2] == "from __future__ import annotations"


def test_inject_future_import_no_duplicates():
    code = textwrap.dedent(
        """\
        from __future__ import annotations
        import os
        """
    )
    updated = _inject_future_annotations_import(code)
    assert updated.count("from __future__ import annotations") == 1


def test_generate_server_code_includes_future_import_for_forward_refs():
    full_code = textwrap.dedent(
        """\
        from typing import List
        from fastapi import FastAPI
        from pydantic import BaseModel, Field
        import uvicorn

        app = FastAPI()

        class ResponseModel(BaseModel):
            items: List[LaterModel] = Field(default_factory=list)

        class LaterModel(BaseModel):
            name: str

        if __name__ == "__main__":
            uvicorn.run(app, host="127.0.0.1", port=8000)
        """
    )
    generated = _generate_server_code(full_code, host="127.0.0.1", instance_db_path="/tmp/test.db")
    assert generated.startswith("from __future__ import annotations\nimport warnings")
    # Should still be valid Python module text.
    ast.parse(generated)


def test_validate_generated_server_code_reports_slot_and_location():
    bad_code = "def broken(:\n    pass\n"
    with pytest.raises(RuntimeError, match=r"generated-server-code-invalid \(slot=7, line=1, offset=12\)"):
        _validate_generated_server_code(bad_code, slot_index=7)

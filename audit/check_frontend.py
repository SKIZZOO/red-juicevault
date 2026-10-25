"""Check Python-emitted browser code using Node, without installing packages."""
import ast
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
tree = ast.parse((root / 'juicevault/web_assets.py').read_text(encoding='utf-8'))
assignment = next(n for n in tree.body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == 'HTML_INDEX' for t in n.targets))
with tempfile.TemporaryDirectory(prefix='juicevault-browser-check-') as directory:
    path = Path(directory) / 'remote.html'
    path.write_text(ast.literal_eval(assignment.value), encoding='utf-8')
    subprocess.run(['node', str(root / 'audit/test_browser.cjs'), str(path)], cwd=root, check=True)

import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / 'scripts/collect_runtime_libraries.py'
spec = importlib.util.spec_from_file_location('runtime_libraries', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RuntimeLibraryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ldd'), 'Linux ldd required')
    def test_collect_real_elf_and_drop_build_only_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'bin').mkdir()
            shutil.copyfile(shutil.which('true'), root/'bin/probe')
            (root/'include').mkdir()
            (root/'include/private.h').write_text('build only')
            (root/'lib').mkdir()
            (root/'lib/private.a').write_bytes(b'archive')
            module.collect(root)
            self.assertTrue((root/'runtime-libraries.json').is_file())
            self.assertTrue(list((root/'lib/runtime').glob('*.so*')))
            self.assertFalse((root/'include').exists())
            self.assertFalse((root/'lib/private.a').exists())


if __name__ == '__main__': unittest.main()

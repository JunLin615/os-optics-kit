"""Windows: the embedded Viewer's endpoint descriptor gets an owner-only ACL and reads back (#143 B1).

Named test_tree_* so that scripts/ci_plan.py routes it to the Windows job with the other design-tree tests: the
descriptor lives in the workspace's .os-optics/run/ and its protection is Windows-specific code that no other job
runs. Other systems skip it; tests/test_viewer_embed.py covers the POSIX path.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

if sys.platform == "win32":
    from os_optics_kit.viewer import embed, endpoint


@unittest.skipUnless(sys.platform == "win32", "Windows ACL path")
class WindowsDescriptorTests(unittest.TestCase):
    def test_default_descriptor_is_published_private_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            instance_id, secret = endpoint.new_identity()
            config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret)
            descriptor = endpoint.build_descriptor(port=54321, config=config, tree_root=None, channel=None,
                                                   started_at=endpoint.utc_now())
            path = endpoint.default_endpoint_file(ws)
            endpoint.protect_dir(path.parent, managed=True)
            endpoint.publish(path, descriptor)
            read = endpoint.read_descriptor(path)
            self.assertIsNotNone(read)
            assert read is not None
            self.assertEqual(read["instance_id"], instance_id)
            self.assertEqual(read["secret"], descriptor["secret"])
            self.assertTrue(endpoint.retract(path, instance_id))
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()

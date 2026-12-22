"""Exercise the patched upstream method without a running ROS master."""
import ast
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from prepare_navigation import patch_endpoint_publish

PUBLISH = '''class SysCommands:
    def publish(self, topic, message_name, queue_size=10, latch=False):
        message_class = self.resolve_message_name(message_name)
        old_node = self.tcp_server.publishers_table.get(topic)
        if old_node is not None:
            self.tcp_server.unregister_node(old_node)
        new_publisher = RosPublisher(topic, message_class, queue_size=queue_size, latch=latch)
        self.tcp_server.publishers_table[topic] = new_publisher
'''


class RegistrationTest(unittest.TestCase):
    def test_duplicate_preserves_connection_changed_options_replace(self):
        created,removed=[],[]
        def publisher(*args,**kwargs):
            p=SimpleNamespace();created.append(p);return p
        namespace={'RosPublisher':publisher}
        patched=patch_endpoint_publish(PUBLISH)
        self.assertEqual(patch_endpoint_publish(patched),patched)
        exec(compile(ast.parse(patched),'<patched Endpoint>','exec'),namespace)
        commands=namespace['SysCommands']()
        commands.tcp_server=SimpleNamespace(publishers_table={},unregister_node=removed.append)
        commands.resolve_message_name=lambda name:name
        commands.publish('/cloud','PointCloud2')
        original=created[0]
        commands.publish('/cloud','PointCloud2')
        self.assertEqual(len(created),1)
        self.assertEqual(removed,[])
        self.assertIs(commands.tcp_server.publishers_table['/cloud'],original)
        for options in [('PointCloud2',20,False),('PointCloud2',20,True),('OtherType',20,True)]:
            old=created[-1]
            commands.publish('/cloud',*options)
            self.assertIs(removed[-1],old)
            self.assertIsNot(created[-1],old)

    def test_unexpected_upstream_fails(self):
        with self.assertRaises(RuntimeError):patch_endpoint_publish('changed upstream')

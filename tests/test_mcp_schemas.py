import asyncio
import unittest
import support  # noqa: F401  points the app at a temporary database
from app.server import mcp

class McpSchemaTests(unittest.TestCase):
    def test_every_required_tool_has_typed_input_and_output(self):
        tools={t.name:t for t in asyncio.run(mcp.list_tools())}
        for name in ('search_restaurants','get_menu','add_to_cart','view_cart','preview_order','place_order','track_order','cancel_order'):
            self.assertIn(name,tools)
            self.assertEqual(tools[name].inputSchema['type'],'object')
            self.assertIsNotNone(tools[name].outputSchema,name)
        self.assertIn('confirmation_id',tools['place_order'].inputSchema['required'])
        self.assertNotIn('user_id',tools['track_order'].outputSchema['properties'])
        self.assertNotIn('description',tools['search_restaurants'].outputSchema['$defs']['Restaurant']['properties'])

if __name__=='__main__':unittest.main()

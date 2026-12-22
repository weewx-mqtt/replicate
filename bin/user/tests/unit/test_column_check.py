"""
Unit tests for the column checking functionality in MQTTReplicate.
"""

import unittest
from unittest import mock

# These tests validate the new check_column_exists function
class TestColumnCheck(unittest.TestCase):
    
    def test_column_exists(self):
        """Test that column checking works when columns exist"""
        # Mock the database cursor and table_info call
        mock_cursor = mock.Mock()
        mock_cursor.fetchall.return_value = [(0, 'dateTime', 'INTEGER', 1, None, 1), 
                                            (1, 'usUnits', 'INTEGER', 1, None, 0)]
        
        # This should not raise an exception
        from user.mqttreplicate import check_column_exists
        try:
            check_column_exists(mock_cursor, 'archive', 'dateTime')
            check_column_exists(mock_cursor, 'archive', 'usUnits')
            self.assertTrue(True)  # If we reach here, tests passed
        except Exception as e:
            self.fail(f"Column check failed unexpectedly: {e}")

    def test_column_missing(self):
        """Test that column checking raises error when columns are missing"""
        # Mock the database cursor with only some columns
        mock_cursor = mock.Mock()
        mock_cursor.fetchall.return_value = [(0, 'dateTime', 'INTEGER', 1, None, 1), 
                                            (1, 'someOtherColumn', 'TEXT', 0, None, 0)]
        
        # This should raise ValueError
        from user.mqttreplicate import check_column_exists
        with self.assertRaises(ValueError) as context:
            check_column_exists(mock_cursor, 'archive', 'usUnits')
        
        self.assertIn("Missing required column", str(context.exception))

    def test_database_connection_error(self):
        """Test error handling when database connection fails"""
        # Mock the database cursor to raise an exception
        mock_cursor = mock.Mock()
        mock_cursor.execute.side_effect = Exception("Database connection failed")
        
        from user.mqttreplicate import check_column_exists
        with self.assertRaises(ValueError) as context:
            check_column_exists(mock_cursor, 'archive', 'dateTime')
        
        self.assertIn("Error checking column", str(context.exception))

if __name__ == '__main__':
    unittest.main()
#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=wrong-import-order
# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import unittest
from unittest.mock import MagicMock, patch

import user.mqttreplicate


class TestMQTTRequesterSchemaValidation(unittest.TestCase):
    """ Tests for schema validation in MQTTRequester to prevent silent data loss. """

    def test_check_all_fields_match_schema_with_missing_fields(self):
        """ Test that the schema validation method raises ValueError for missing fields. """
        # Create a mock database manager
        db_manager = MagicMock()
        
        # Configure the mock to return proper PRAGMA table_info response
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ('dateTime', 'INTEGER', 1, None, None, 1),
            ('usUnits', 'INTEGER', 1, None, None, 0)
        ]
        
        mock_db = MagicMock()
        mock_db.cursor.return_value = mock_cursor
        db_manager.db = mock_db
        
        # Create a requester instance
        with patch('user.mqttreplicate.threading'):
            with patch('user.mqttreplicate.paho.mqtt'):
                with patch('user.mqttcommon.Logger'):
                    with patch('user.mqttreplicate.weewx.manager'):
                        with patch('user.mqttreplicate.MQTTClient'):
                            # Create a simple instance of MQTTRequester
                            requester = user.mqttreplicate.MQTTRequester.__new__(user.mqttreplicate.MQTTRequester)
                            requester._schema_cache = {}  # Initialize the schema cache
                            requester.logger = MagicMock()
                            
                            # Test missing fields - should raise ValueError
                            with self.assertRaises(ValueError) as context:
                                requester._check_all_fields_match_schema(
                                    db_manager, 
                                    'archive', 
                                    {'dateTime', 'usUnits', 'dewpt'}  # dewpt is not in schema
                                )
                            
                            # Check that the error message contains expected content
                            error_message = str(context.exception)
                            self.assertIn("Field(s)", error_message)
                            self.assertIn("dewpt", error_message)
                            self.assertIn("in 'archive'", error_message)

    def test_check_all_fields_match_schema_multiple_missing_fields(self):
        """ Test that the schema validation method handles multiple missing fields. """
        # Create a mock database manager
        db_manager = MagicMock()
        
        # Configure the mock to return proper PRAGMA table_info response
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ('dateTime', 'INTEGER', 1, None, None, 1),
            ('usUnits', 'INTEGER', 1, None, None, 0)
        ]
        
        mock_db = MagicMock()
        mock_db.cursor.return_value = mock_cursor
        db_manager.db = mock_db
        
        # Create a requester instance
        with patch('user.mqttreplicate.threading'):
            with patch('user.mqttreplicate.paho.mqtt'):
                with patch('user.mqttcommon.Logger'):
                    with patch('user.mqttreplicate.weewx.manager'):
                        with patch('user.mqttreplicate.MQTTClient'):
                            # Create a simple instance of MQTTRequester
                            requester = user.mqttreplicate.MQTTRequester.__new__(user.mqttreplicate.MQTTRequester)
                            requester._schema_cache = {}  # Initialize the schema cache
                            requester.logger = MagicMock()
                            
                            # Test multiple missing fields - should raise ValueError
                            with self.assertRaises(ValueError) as context:
                                requester._check_all_fields_match_schema(
                                    db_manager, 
                                    'archive', 
                                    {'dateTime', 'usUnits', 'dewpt', 'windChill'}  # Both missing
                                )
                            
                            # Check that the error message contains expected content
                            error_message = str(context.exception)
                            self.assertIn("Field(s)", error_message)
                            self.assertIn("dewpt", error_message)
                            self.assertIn("windChill", error_message)
                            self.assertIn("in 'archive'", error_message)

    def test_schema_validation_error_message_format(self):
        """ Test that error messages are properly formatted. """
        # Create a mock database manager
        db_manager = MagicMock()
        
        # Configure the mock to return proper PRAGMA table_info response
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ('dateTime', 'INTEGER', 1, None, None, 1),
            ('usUnits', 'INTEGER', 1, None, None, 0)
        ]
        
        mock_db = MagicMock()
        mock_db.cursor.return_value = mock_cursor
        db_manager.db = mock_db
        
        # Create a requester instance
        with patch('user.mqttreplicate.threading'):
            with patch('user.mqttreplicate.paho.mqtt'):
                with patch('user.mqttcommon.Logger'):
                    with patch('user.mqttreplicate.weewx.manager'):
                        with patch('user.mqttreplicate.MQTTClient'):
                            # Create a simple instance of MQTTRequester
                            requester = user.mqttreplicate.MQTTRequester.__new__(user.mqttreplicate.MQTTRequester)
                            requester._schema_cache = {}  # Initialize the schema cache
                            requester.logger = MagicMock()
                            
                            # Test error message formatting
                            with self.assertRaises(ValueError) as context:
                                requester._check_all_fields_match_schema(
                                    db_manager, 
                                    'archive', 
                                    {'dewpt'}
                                )
                            
                            error_message = str(context.exception)
                            
                            # Check that all expected elements are in the error message
                            self.assertIn("Field(s)", error_message)
                            self.assertIn("dewpt", error_message)
                            self.assertIn("in 'archive'", error_message)


if __name__ == '__main__':
    unittest.main()
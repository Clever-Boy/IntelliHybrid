"""
IntelliHybrid — Test Suite
Tests config loading, DynamoDB provisioning, and sync engine.
Uses moto for mocking AWS services.
"""

import os
import pytest
import yaml
from unittest.mock import MagicMock, patch
from decimal import Decimal


# ------------------------------------------------------------------ #
#  Fixtures
# ------------------------------------------------------------------ #

SAMPLE_CONFIG = {
    "aws": {
        "region": "us-east-1",
        "account_id": "123456789012",
        "access_key_id": "AKIAIOSFODNN7EXAMPLE",
        "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    },
    "onprem": {
        "subnet_cidr": "192.168.0.0/16",
        "database": {
            "type": "mysql",
            "host": "192.168.1.100",
            "port": 3306,
            "name": "testdb",
            "username": "testuser",
            "password": "testpass",
            "ssl": False,
        },
        "vpn": {
            "type": "site-to-site",
            "customer_gateway_ip": "203.0.113.10",
            "bgp_asn": 65000,
        },
    },
    "dynamodb": {
        "tables": [
            {
                "name": "test-users",
                "partition_key": {"name": "userId", "type": "S"},
                "billing_mode": "PAY_PER_REQUEST",
                "encryption": False,
                "point_in_time_recovery": False,
            },
            {
                "name": "test-orders",
                "partition_key": {"name": "orderId", "type": "S"},
                "sort_key": {"name": "createdAt", "type": "N"},
                "billing_mode": "PAY_PER_REQUEST",
                "encryption": False,
                "point_in_time_recovery": False,
            },
        ]
    },
    "log_level": "DEBUG",
    "sync_interval_seconds": 10,
}


@pytest.fixture
def config_file(tmp_path):
    """Write sample config to a temp YAML file and return its path."""
    path = tmp_path / "config.yaml"
    with open(path, "w") as f:
        yaml.dump(SAMPLE_CONFIG, f)
    return str(path)


# ------------------------------------------------------------------ #
#  Config Loader Tests
# ------------------------------------------------------------------ #

class TestConfigLoader:
    def test_loads_successfully(self, config_file):
        from intellihybrid.core.config_loader import ConfigLoader
        cfg = ConfigLoader(config_file).load()
        assert cfg.aws.region == "us-east-1"
        assert cfg.onprem.database.type == "mysql"
        assert cfg.onprem.database.host == "192.168.1.100"
        assert len(cfg.dynamodb.tables) == 2

    def test_resolves_env_vars(self, tmp_path):
        from intellihybrid.core.config_loader import ConfigLoader
        os.environ["TEST_SECRET"] = "resolved_value"
        raw = dict(SAMPLE_CONFIG)
        raw["aws"] = dict(raw["aws"])
        raw["aws"]["secret_access_key"] = "${TEST_SECRET}"
        path = tmp_path / "config_env.yaml"
        with open(path, "w") as f:
            yaml.dump(raw, f)
        cfg = ConfigLoader(str(path)).load()
        assert cfg.aws.secret_access_key == "resolved_value"
        del os.environ["TEST_SECRET"]

    def test_raises_on_missing_env_var(self, tmp_path):
        from intellihybrid.core.config_loader import ConfigLoader
        raw = dict(SAMPLE_CONFIG)
        raw["aws"] = dict(raw["aws"])
        raw["aws"]["access_key_id"] = "${NONEXISTENT_VAR_12345}"
        path = tmp_path / "config_bad.yaml"
        with open(path, "w") as f:
            yaml.dump(raw, f)
        with pytest.raises(EnvironmentError, match="NONEXISTENT_VAR_12345"):
            ConfigLoader(str(path)).load()

    def test_invalid_db_type_raises(self, tmp_path):
        from intellihybrid.core.config_loader import ConfigLoader
        raw = dict(SAMPLE_CONFIG)
        raw["onprem"] = dict(raw["onprem"])
        raw["onprem"]["database"] = dict(raw["onprem"]["database"])
        raw["onprem"]["database"]["type"] = "mongodb"
        path = tmp_path / "config_baddb.yaml"
        with open(path, "w") as f:
            yaml.dump(raw, f)
        with pytest.raises(ValueError, match="Invalid database type"):
            ConfigLoader(str(path)).load()

    def test_file_not_found(self):
        from intellihybrid.core.config_loader import ConfigLoader
        with pytest.raises(FileNotFoundError):
            ConfigLoader("/nonexistent/path/config.yaml").load()

    def test_table_partition_key_validated(self, tmp_path):
        from intellihybrid.core.config_loader import ConfigLoader
        raw = dict(SAMPLE_CONFIG)
        raw["dynamodb"] = {
            "tables": [{
                "name": "bad-table",
                "partition_key": {"name": "id", "type": "X"},  # invalid type
            }]
        }
        path = tmp_path / "config_badkey.yaml"
        with open(path, "w") as f:
            yaml.dump(raw, f)
        with pytest.raises(ValueError, match="partition_key type"):
            ConfigLoader(str(path)).load()


# ------------------------------------------------------------------ #
#  DynamoDB Manager Tests (moto)
# ------------------------------------------------------------------ #

class TestDynamoDBManager:

    @pytest.fixture(autouse=True)
    def aws_mock(self):
        """Mock AWS credentials and use moto."""
        os.environ.update({
            "AWS_DEFAULT_REGION": "us-east-1",
            "AWS_ACCESS_KEY_ID": "testing",
            "AWS_SECRET_ACCESS_KEY": "testing",
            "AWS_SECURITY_TOKEN": "testing",
            "AWS_SESSION_TOKEN": "testing",
        })

    def test_provision_creates_tables(self, config_file):
        try:
            from moto import mock_aws
        except ImportError:
            pytest.skip("moto not installed")

        from intellihybrid.core.config_loader import ConfigLoader
        from intellihybrid.aws.dynamodb import DynamoDBManager

        with mock_aws():
            cfg = ConfigLoader(config_file).load()
            mgr = DynamoDBManager(cfg)
            results = mgr.provision_all_tables()
            assert results["test-users"] == "CREATED"
            assert results["test-orders"] == "CREATED"

    def test_table_exists_not_recreated(self, config_file):
        try:
            from moto import mock_aws
        except ImportError:
            pytest.skip("moto not installed")

        from intellihybrid.core.config_loader import ConfigLoader
        from intellihybrid.aws.dynamodb import DynamoDBManager

        with mock_aws():
            cfg = ConfigLoader(config_file).load()
            mgr = DynamoDBManager(cfg)
            mgr.provision_all_tables()
            results = mgr.provision_all_tables()
            assert results["test-users"] == "EXISTS"

    def test_put_and_get_item(self, config_file):
        try:
            from moto import mock_aws
        except ImportError:
            pytest.skip("moto not installed")

        from intellihybrid.core.config_loader import ConfigLoader
        from intellihybrid.aws.dynamodb import DynamoDBManager

        with mock_aws():
            cfg = ConfigLoader(config_file).load()
            mgr = DynamoDBManager(cfg)
            mgr.provision_all_tables()

            item = {"userId": "user-1", "name": "Alice", "age": Decimal("30")}
            mgr.put_item("test-users", item)

            fetched = mgr.get_item("test-users", {"userId": "user-1"})
            assert fetched is not None
            assert fetched["name"] == "Alice"

    def test_batch_write(self, config_file):
        try:
            from moto import mock_aws
        except ImportError:
            pytest.skip("moto not installed")

        from intellihybrid.core.config_loader import ConfigLoader
        from intellihybrid.aws.dynamodb import DynamoDBManager

        with mock_aws():
            cfg = ConfigLoader(config_file).load()
            mgr = DynamoDBManager(cfg)
            mgr.provision_all_tables()

            items = [{"userId": f"user-{i}", "name": f"User {i}"} for i in range(10)]
            written = mgr.batch_write("test-users", items)
            assert written == 10


# ------------------------------------------------------------------ #
#  Serialization Tests
# ------------------------------------------------------------------ #

class TestSerialization:
    def test_float_to_decimal(self):
        from intellihybrid.bridge.sync import _serialize_for_dynamo
        result = _serialize_for_dynamo({"price": 9.99})
        assert isinstance(result["price"], Decimal)
        assert result["price"] == Decimal("9.99")

    def test_nested_dict(self):
        from intellihybrid.bridge.sync import _serialize_for_dynamo
        result = _serialize_for_dynamo({"outer": {"inner": 1.5}})
        assert isinstance(result["outer"]["inner"], Decimal)

    def test_list_items(self):
        from intellihybrid.bridge.sync import _serialize_for_dynamo
        result = _serialize_for_dynamo([1.1, 2.2, "hello"])
        assert isinstance(result[0], Decimal)
        assert result[2] == "hello"

    def test_row_fingerprint_deterministic(self):
        from intellihybrid.bridge.sync import _row_fingerprint
        row = {"id": 1, "name": "Alice", "value": 42.5}
        fp1 = _row_fingerprint(row)
        fp2 = _row_fingerprint(row)
        assert fp1 == fp2

    def test_row_fingerprint_changes_on_mutation(self):
        from intellihybrid.bridge.sync import _row_fingerprint
        row1 = {"id": 1, "name": "Alice"}
        row2 = {"id": 1, "name": "Bob"}
        assert _row_fingerprint(row1) != _row_fingerprint(row2)


# ------------------------------------------------------------------ #
#  SQL Identifier Quoting Tests (issue #11)
# ------------------------------------------------------------------ #

class TestIdentifierQuoting:
    @pytest.mark.parametrize(
        "db_type,crafted,escaped",
        [
            ("mysql", "id`; DROP TABLE users; --", "`id``; DROP TABLE users; --`"),
            ("postgres", 'id"; DROP TABLE users; --', '"id""; DROP TABLE users; --"'),
            ("mssql", "id]; DROP TABLE users; --", "[id]]; DROP TABLE users; --]"),
            ("oracle", 'id"; DROP TABLE users; --', '"ID""; DROP TABLE USERS; --"'),
        ],
    )
    def test_crafted_key_cannot_break_out_of_identifier(
        self, db_type, crafted, escaped
    ):
        from intellihybrid.bridge.sync import SyncEngine

        engine = object.__new__(SyncEngine)
        engine.db = MagicMock()
        engine.db.execute_write.return_value = 1

        engine._upsert_to_onprem("users", {crafted: "1", "name": "Alice"}, db_type)

        sql = engine.db.execute_write.call_args[0][0]
        assert escaped in sql
        # The crafted text only appears inside the escaped identifier.
        assert sql.count("DROP TABLE") == sql.count(escaped)

    def test_table_name_is_quoted(self):
        from intellihybrid.bridge.sync import _quote_identifier

        assert _quote_identifier("users`; DROP TABLE x; --", "mysql") == (
            "`users``; DROP TABLE x; --`"
        )

    @pytest.mark.parametrize("bad", ["", "a\x00b", None, 42])
    def test_invalid_identifier_rejected(self, bad):
        from intellihybrid.bridge.sync import _quote_identifier

        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _quote_identifier(bad, "postgres")

    def test_empty_item_rejected(self):
        from intellihybrid.bridge.sync import SyncEngine

        engine = object.__new__(SyncEngine)
        engine.db = MagicMock()
        with pytest.raises(ValueError, match="no attributes"):
            engine._upsert_to_onprem("users", {}, "mysql")
        engine.db.execute_write.assert_not_called()


class TestDisconnectWithoutConnect:
    """Issue #9: disconnect() must not raise if connect() never ran/failed."""

    @pytest.mark.parametrize(
        "connector_name",
        ["MySQLConnector", "PostgreSQLConnector", "OracleConnector", "SQLServerConnector"],
    )
    def test_disconnect_before_connect_is_noop(self, connector_name):
        from intellihybrid.core.config_loader import DatabaseConfig
        from intellihybrid.onprem import database

        config = DatabaseConfig(
            type="mysql", host="localhost", port=3306, name="db",
            username="u", password="p",
        )
        connector = getattr(database, connector_name)(config)
        connector.disconnect()  # must not raise AttributeError
        connector.disconnect()  # idempotent

    def test_disconnect_clears_connection(self):
        from intellihybrid.core.config_loader import DatabaseConfig
        from intellihybrid.onprem.database import MySQLConnector

        config = DatabaseConfig(
            type="mysql", host="localhost", port=3306, name="db",
            username="u", password="p",
        )
        connector = MySQLConnector(config)
        connector._connection = MagicMock()
        connector.disconnect()
        assert connector._connection is None
        connector.disconnect()  # second call is a no-op


class TestMssqlUpsert:
    """Issue #3: SQL Server upsert must update existing rows, not skip them."""

    def _run(self, item):
        from intellihybrid.bridge.sync import SyncEngine

        engine = object.__new__(SyncEngine)
        engine.db = MagicMock()
        engine.db.execute_write.return_value = 1
        engine._upsert_to_onprem("users", item, "mssql")
        return engine.db.execute_write.call_args[0]

    def test_mssql_upsert_updates_existing_rows(self):
        sql, params = self._run({"id": "1", "name": "Alice", "age": "30"})
        assert sql.startswith("MERGE INTO [users] AS t")
        assert "ON t.[id]=s.[id]" in sql
        assert "WHEN MATCHED THEN UPDATE SET t.[name]=s.[name], t.[age]=s.[age]" in sql
        assert "WHEN NOT MATCHED THEN INSERT ([id], [name], [age])" in sql
        assert "VALUES (s.[id], s.[name], s.[age])" in sql
        assert "IF NOT EXISTS" not in sql
        # One placeholder per column, values bound once, in column order.
        assert sql.count("?") == 3
        assert params == ("1", "Alice", "30")

    def test_mssql_upsert_key_only_item_has_no_empty_update(self):
        sql, params = self._run({"id": "1"})
        assert "WHEN MATCHED" not in sql
        assert "WHEN NOT MATCHED THEN INSERT ([id]) VALUES (s.[id])" in sql
        assert params == ("1",)


class TestUpsertValueTypes:
    """Issue #4: upsert values must keep their type, NULL must stay NULL."""

    def _params(self, item, db_type):
        from intellihybrid.bridge.sync import SyncEngine

        engine = object.__new__(SyncEngine)
        engine.db = MagicMock()
        engine.db.execute_write.return_value = 1
        engine._upsert_to_onprem("users", item, db_type)
        return engine.db.execute_write.call_args[0][1]

    @pytest.mark.parametrize(
        "db_type", ["mysql", "postgres", "mssql", "oracle"]
    )
    def test_scalar_types_are_not_stringified(self, db_type):
        from datetime import date, datetime, timezone

        joined = date(2026, 1, 2)
        seen_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        params = self._params(
            {
                "id": 1,
                "name": "Alice",
                "age": 30,
                "balance": Decimal("12.34"),
                "score": 9.5,
                "active": True,
                "deleted_at": None,
                "joined": joined,
                "seen_at": seen_at,
                "blob": b"\x00\x01",
            },
            db_type,
        )
        assert params[0] == 1 and isinstance(params[0], int)
        assert params[1] == "Alice"
        assert params[2] == 30 and isinstance(params[2], int)
        assert params[3] == Decimal("12.34")
        assert params[4] == 9.5 and isinstance(params[4], float)
        assert params[5] is True
        # The headline bug: NULL was written as the literal text "None".
        assert params[6] is None
        assert params[7] == joined
        assert params[8] == seen_at
        assert params[9] == b"\x00\x01"

    def test_nested_values_become_json_not_python_repr(self):
        import json

        params = self._params(
            {
                "id": 1,
                "profile": {"city": "Pune", "visits": Decimal("3")},
                "tags": ["a", "b"],
                "scores": {Decimal("2"), Decimal("10")},
            },
            "postgres",
        )
        assert json.loads(params[1]) == {"city": "Pune", "visits": 3}
        assert json.loads(params[2]) == ["a", "b"]
        assert json.loads(params[3]) == [2, 10]

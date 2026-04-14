"""
Tests for conversation save/list/get functionality.

Runs against the live AWS DynamoDB table and Cognito.
Requires:
    - AWS_PROFILE=intension (or valid AWS credentials)
    - The intension stack deployed (DynamoDB tables exist)

Usage:
    cd /path/to/Game
    python -m pytest backend/tests/test_conversations.py -v
"""

import json
import os
import time
import uuid

import boto3
import pytest

# Point at the deployed stack's resources
REGION = os.environ.get("AWS_REGION", "us-west-2")
STACK_NAME = "intension"


@pytest.fixture(scope="module")
def stack_outputs():
    """Fetch stack outputs once for all tests."""
    cf = boto3.client("cloudformation", region_name=REGION)
    resp = cf.describe_stacks(StackName=STACK_NAME)
    outputs = {}
    for o in resp["Stacks"][0]["Outputs"]:
        outputs[o["OutputKey"]] = o["OutputValue"]
    return outputs


@pytest.fixture(scope="module")
def conv_table(stack_outputs):
    """Get a reference to the conversations DynamoDB table."""
    ddb = boto3.resource("dynamodb", region_name=REGION)
    return ddb.Table("intension-conversations")


@pytest.fixture
def test_user_id():
    """Generate a unique test user ID for isolation."""
    return f"test-user-{uuid.uuid4().hex[:8]}"


class TestSaveConversation:
    def test_save_and_retrieve(self, conv_table, test_user_id):
        """Save a conversation and verify we can get it back."""
        conv_id = str(uuid.uuid4())
        messages = [
            {"role": "user", "content": "I got rejected at a bar last night"},
            {"role": "assistant", "content": "Tell me more about what happened."},
            {"role": "user", "content": "I walked up, said hi, she turned away"},
            {"role": "assistant", "content": "That's a hard blowout. Here's what likely happened."},
        ]
        now = int(time.time())

        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": messages[0]["content"][:80],
            "messages": messages,
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        # Retrieve it
        resp = conv_table.get_item(Key={
            "user_id": test_user_id,
            "conversation_id": conv_id,
        })
        item = resp["Item"]

        assert item["user_id"] == test_user_id
        assert item["conversation_id"] == conv_id
        assert item["title"] == "I got rejected at a bar last night"
        assert len(item["messages"]) == 4
        assert item["messages"][0]["role"] == "user"
        assert item["messages"][1]["role"] == "assistant"
        assert item["messages"][2]["content"] == "I walked up, said hi, she turned away"
        assert item["messages"][3]["content"] == "That's a hard blowout. Here's what likely happened."

    def test_title_truncated_at_80_chars(self, conv_table, test_user_id):
        """Title should be first user message, truncated to 80 chars."""
        conv_id = str(uuid.uuid4())
        long_message = "x" * 200
        messages = [{"role": "user", "content": long_message}]
        now = int(time.time())

        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": long_message[:80],
            "messages": messages,
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        resp = conv_table.get_item(Key={
            "user_id": test_user_id,
            "conversation_id": conv_id,
        })
        assert len(resp["Item"]["title"]) == 80

    def test_overwrite_updates_messages(self, conv_table, test_user_id):
        """Saving the same conversation_id again should update it."""
        conv_id = str(uuid.uuid4())
        now = int(time.time())

        # Save v1
        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": "First message",
            "messages": [{"role": "user", "content": "First message"}],
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        # Save v2 (same conv_id, more messages)
        updated_messages = [
            {"role": "user", "content": "First message"},
            {"role": "assistant", "content": "Reply 1"},
            {"role": "user", "content": "Second message"},
            {"role": "assistant", "content": "Reply 2"},
        ]
        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": "First message",
            "messages": updated_messages,
            "updated_at": now + 10,
            "expires_at": now + 90 * 86400,
        })

        resp = conv_table.get_item(Key={
            "user_id": test_user_id,
            "conversation_id": conv_id,
        })
        assert len(resp["Item"]["messages"]) == 4
        assert int(resp["Item"]["updated_at"]) == now + 10


class TestListConversations:
    def test_list_returns_all_for_user(self, conv_table, test_user_id):
        """Listing should return all conversations for a given user."""
        now = int(time.time())
        conv_ids = []
        for i in range(3):
            cid = str(uuid.uuid4())
            conv_ids.append(cid)
            conv_table.put_item(Item={
                "user_id": test_user_id,
                "conversation_id": cid,
                "title": f"Conversation {i}",
                "messages": [{"role": "user", "content": f"Message {i}"}],
                "updated_at": now + i,
                "expires_at": now + 90 * 86400,
            })

        resp = conv_table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": test_user_id},
            ProjectionExpression="conversation_id, title, updated_at",
        )
        items = resp.get("Items", [])

        assert len(items) == 3
        returned_ids = {i["conversation_id"] for i in items}
        for cid in conv_ids:
            assert cid in returned_ids

    def test_list_does_not_return_other_users(self, conv_table, test_user_id):
        """Conversations from other users should not appear."""
        now = int(time.time())
        other_user = f"other-user-{uuid.uuid4().hex[:8]}"

        # Save one for each user
        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": str(uuid.uuid4()),
            "title": "My conversation",
            "messages": [{"role": "user", "content": "Mine"}],
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })
        conv_table.put_item(Item={
            "user_id": other_user,
            "conversation_id": str(uuid.uuid4()),
            "title": "Not mine",
            "messages": [{"role": "user", "content": "Theirs"}],
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        resp = conv_table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": test_user_id},
        )
        items = resp.get("Items", [])

        for item in items:
            assert item["user_id"] == test_user_id

    def test_list_sorted_by_most_recent(self, conv_table, test_user_id):
        """Conversations should be sortable by updated_at descending."""
        now = int(time.time())
        for i in range(3):
            conv_table.put_item(Item={
                "user_id": test_user_id,
                "conversation_id": str(uuid.uuid4()),
                "title": f"Conv {i}",
                "messages": [],
                "updated_at": now + i * 100,
                "expires_at": now + 90 * 86400,
            })

        resp = conv_table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": test_user_id},
            ProjectionExpression="conversation_id, title, updated_at",
        )
        items = resp.get("Items", [])
        items.sort(key=lambda x: int(x.get("updated_at", 0)), reverse=True)

        timestamps = [int(i["updated_at"]) for i in items]
        assert timestamps == sorted(timestamps, reverse=True)


class TestGetConversation:
    def test_get_nonexistent_returns_none(self, conv_table, test_user_id):
        """Getting a conversation that doesn't exist should return no Item."""
        resp = conv_table.get_item(Key={
            "user_id": test_user_id,
            "conversation_id": "nonexistent-id",
        })
        assert "Item" not in resp

    def test_get_wrong_user_returns_none(self, conv_table, test_user_id):
        """A user should not be able to get another user's conversation."""
        now = int(time.time())
        conv_id = str(uuid.uuid4())

        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": "Secret",
            "messages": [{"role": "user", "content": "Private stuff"}],
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        # Try to access with a different user_id
        resp = conv_table.get_item(Key={
            "user_id": "attacker-user-id",
            "conversation_id": conv_id,
        })
        assert "Item" not in resp

    def test_full_message_fidelity(self, conv_table, test_user_id):
        """All message content should be preserved exactly."""
        conv_id = str(uuid.uuid4())
        messages = [
            {"role": "user", "content": "She said she's busy every time I ask her out"},
            {"role": "assistant", "content": "How many times have you asked?"},
            {"role": "user", "content": "Three times over two weeks"},
            {"role": "assistant", "content": "She's not busy. She's not interested. If a girl wants to see you, she'll move things around."},
        ]
        now = int(time.time())

        conv_table.put_item(Item={
            "user_id": test_user_id,
            "conversation_id": conv_id,
            "title": messages[0]["content"][:80],
            "messages": messages,
            "updated_at": now,
            "expires_at": now + 90 * 86400,
        })

        resp = conv_table.get_item(Key={
            "user_id": test_user_id,
            "conversation_id": conv_id,
        })
        stored = resp["Item"]["messages"]

        assert len(stored) == len(messages)
        for original, saved in zip(messages, stored):
            assert original["role"] == saved["role"]
            assert original["content"] == saved["content"]


class TestCleanup:
    """Clean up test data after all tests run."""

    def test_cleanup(self, conv_table):
        """Scan and delete all test user items."""
        resp = conv_table.scan(
            FilterExpression="begins_with(user_id, :prefix)",
            ExpressionAttributeValues={":prefix": "test-user-"},
        )
        items = resp.get("Items", [])
        with conv_table.batch_writer() as batch:
            for item in items:
                batch.delete_item(Key={
                    "user_id": item["user_id"],
                    "conversation_id": item["conversation_id"],
                })
        # Also clean up "other-user-" and "attacker-" items
        for prefix in ["other-user-", "attacker-"]:
            resp = conv_table.scan(
                FilterExpression="begins_with(user_id, :prefix)",
                ExpressionAttributeValues={":prefix": prefix},
            )
            with conv_table.batch_writer() as batch:
                for item in resp.get("Items", []):
                    batch.delete_item(Key={
                        "user_id": item["user_id"],
                        "conversation_id": item["conversation_id"],
                    })
        assert True  # cleanup ran

-- Customers we could not reach stay callable. Adds and converts; removes nothing.
-- "Stop calling" used to pretend 3 tries were used. With 5 tries possible it needs its own mark.
ALTER TABLE policies ADD COLUMN calls_stopped_at TEXT;
UPDATE policies SET calls_stopped_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
  WHERE renewed = 0 AND cycle_attempts >= 3 AND cycle_attempts > (
    SELECT COUNT(DISTINCT c.id) FROM calls c, json_each(c.policy_nos) j
    WHERE j.value = policies.policy_no AND c.kind = 'customer' AND c.dialled_number = c.mobile
      AND json_extract(CASE WHEN json_valid(c.extracted) THEN c.extracted ELSE '{}' END, '$.placementRejected') IS NOT 1
      AND date(c.placed_at, '+330 minutes') >= date(policies.to_date, '-30 days'));

-- "Couldn't reach" is news for Dad, not a customer waiting for him, so it must not block calls.
UPDATE todos SET kind = 'not_reached' WHERE kind = 'call_back_dad' AND detail LIKE 'Couldn''t reach %';
UPDATE todos SET done_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
  WHERE kind = 'not_reached' AND done_at IS NULL AND EXISTS (
    SELECT 1 FROM todos newer WHERE newer.kind = 'not_reached' AND newer.done_at IS NULL AND newer.mobile = todos.mobile
      AND (newer.created_at > todos.created_at OR (newer.created_at = todos.created_at AND newer.id > todos.id)));

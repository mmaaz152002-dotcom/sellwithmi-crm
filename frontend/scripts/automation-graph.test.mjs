/* Steps JSON <-> canvas graph round-trip tests (visual builder Phase A).
 * Node's built-in runner + type stripping, like navigation.test.mjs:
 *   npm run test:graph */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ACTION_TYPES, defaultStep, deleteStep, duplicateStep, graphToSteps,
  insertStep, moveStep, stepsToGraph, updateStep,
} from "../src/lib/automationGraph.ts";

const roundTrip = (steps, conditions = null) =>
  graphToSteps(stepsToGraph("manual", "Manual", conditions, steps).nodes);

test("empty and simple sequences round-trip; trigger/end/gate present", () => {
  assert.deepEqual(roundTrip([]), []);
  const steps = [
    { type: "add_tag", config: { tag_name: "VIP" } },
    { type: "wait", config: { days: 3, hours: 2 } },
    { type: "notify", config: { target: "owner", title: "Hi" } },
  ];
  assert.deepEqual(roundTrip(steps), steps);
  const { nodes, edges } = stepsToGraph("tag_added", "Tag added",
    { match: "all", conditions: [{ field: "lead_score", op: "gte", value: 50 }] }, steps);
  assert.equal(nodes[0].data.kind, "trigger");
  assert.equal(nodes[1].data.kind, "conditions");
  assert.equal(nodes.at(-1).data.kind, "end");
  // Every connector carries a "+" insert target.
  assert.ok(edges.length >= steps.length + 1);
  assert.ok(edges.every((e) => e.data.insert && Array.isArray(e.data.insert.parentPath)));
});

test("branch Yes/No columns merge back and round-trip nested branches", () => {
  const steps = [
    { type: "wait", config: { days: 1 } },
    { type: "branch", config: {
        conditions: { match: "any", conditions: [
          { field: "tag", op: "eq", value: "VIP", note: "keep me" }] },
        then_steps: [
          { type: "send_email", config: { template_name: "Welcome" } },
          { type: "branch", config: {
              conditions: { match: "all", conditions: [
                { field: "lead_score", op: "gt", value: 80 }] },
              then_steps: [{ type: "move_deal", config: { stage_name: "Won" } }],
              else_steps: [] } },
        ],
        else_steps: [{ type: "add_tag", config: { tag_name: "Cold" } }] } },
    { type: "create_next_action", config: { title: "Follow up", due_in_days: 1 } },
  ];
  assert.deepEqual(roundTrip(steps), steps);
  const { nodes, edges } = stepsToGraph("manual", "", null, steps);
  const yes = edges.filter((e) => e.label === "Yes");
  const no = edges.filter((e) => e.label === "No");
  assert.ok(yes.length >= 2 && no.length >= 2);
  // Both columns merge into the step after the branch.
  const after = nodes.find((n) => n.data.path?.join() === "2");
  const intoAfter = edges.filter((e) => e.target === after.id);
  // Nested branch contributes its Yes tail + empty-No exit, outer No tail = 3.
  assert.equal(intoAfter.length, 3);
  // Yes column is left of No column.
  const thenNode = nodes.find((n) => n.data.path?.join() === "1,then,0");
  const elseNode = nodes.find((n) => n.data.path?.join() === "1,else,0");
  assert.ok(thenNode.position.x < elseNode.position.x);
  // Empty else of nested branch still gets a No connector with insert target.
  assert.ok(edges.some((e) => e.label === "No"
    && e.data.insert.parentPath.join() === "1,then,1,else"));
});

test("all action types and unknown config keys are preserved", () => {
  const steps = ACTION_TYPES.map((type) => {
    const step = defaultStep(type);
    step.config = { ...step.config, future_key: { nested: [1, 2] }, legacy: "x" };
    step.extra_step_key = true;
    if (type === "branch") {
      step.config.then_steps = [{ type: "wait", config: { hours: 5, odd: null } }];
      step.config.else_steps = [{ type: "ai", config: { action: "draft", goal: "g" } }];
    }
    return step;
  });
  assert.deepEqual(roundTrip(steps), steps);
  // Unknown step type survives too (forward compatibility).
  const future = [{ type: "send_whatsapp", config: { template: "hi" }, v: 2 }];
  assert.deepEqual(roundTrip(future), future);
});

test("insert/delete/duplicate/move/update within columns", () => {
  let steps = [
    { type: "add_tag", config: { tag_name: "A" } },
    { type: "branch", config: {
        conditions: { match: "all", conditions: [{ field: "tag", op: "eq", value: "A" }] },
        then_steps: [{ type: "wait", config: { days: 1 } },
                     { type: "notify", config: { title: "n" } }],
        else_steps: [] } },
  ];
  steps = insertStep(steps, { parentPath: [1, "else"], index: 0 },
                     { type: "add_tag", config: { tag_name: "B" } });
  assert.equal(steps[1].config.else_steps[0].config.tag_name, "B");
  steps = insertStep(steps, { parentPath: [], index: 0 },
                     { type: "wait", config: { hours: 1 } });
  assert.equal(steps[0].type, "wait");
  steps = moveStep(steps, [2, "then", 1], 0);
  assert.equal(steps[2].config.then_steps[0].type, "notify");
  steps = duplicateStep(steps, [2, "then", 0]);
  assert.equal(steps[2].config.then_steps.length, 3);
  steps = updateStep(steps, [1], { type: "add_tag", config: { tag_name: "A2" } });
  assert.equal(steps[1].config.tag_name, "A2");
  steps = deleteStep(steps, [2, "then", 0]);
  assert.equal(steps[2].config.then_steps.length, 2);
  assert.deepEqual(roundTrip(steps), steps);
});

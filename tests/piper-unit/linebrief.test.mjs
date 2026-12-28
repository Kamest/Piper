// The brief at a line's first gate (linebrief.ts): what the human reads first, and the recommended answers.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { briefQuestions, briefSections } from '../../piper/web/dist/linebrief.js';
import { inlineText } from '../../piper/web/dist/markdown.js';

const BRIEF = `# Brief: Paginate the list

## Summary

Pages of 50.

## Requirements

**List**

1. 50 per page.
2. A page in the address.

**Search**

3. Starts at page 1.

## Files expected to change

- \`src/list.js\`

## How it will be verified

1. Unit tests.

## Open questions

1. **How many per page?** Recommendation: 50, as elsewhere.
2. **Does the export keep to the page?** Today it writes everything.
   - The issue does not say.
   - Recommendation: no, it exports all.
3. **Should it be a setting?** Nobody asked for it.
4. **Which order?**
   **Recommendation:** by name.
   - The list has it today.

## Notes

- One file is gone.
`;

test('the summary and the questions come first, the rest keeps its order and its counts', () => {
  const s = briefSections(BRIEF);
  assert.deepEqual(s.map((x) => x.key), ['summary', 'questions', 'requirements', 'files', 'verify', 'notes']);
  assert.equal(s.find((x) => x.key === 'requirements').count, 3);   // over the groups
});

test('a question shows its recommended answer apart from the reasons, wherever the agent put it', () => {
  const q = briefQuestions(briefSections(BRIEF).find((x) => x.key === 'questions').blocks);
  assert.deepEqual(q.map((x) => [x.n, inlineText(x.ask).trim(), inlineText(x.recommended).trim()]), [
    [1, 'How many per page?', '50, as elsewhere.'],
    [2, 'Does the export keep to the page?', 'no, it exports all.'],
    [3, 'Should it be a setting?', ''],
    [4, 'Which order?', 'by name.'],
  ]);
  assert.equal(q[0].more.length, 0);
  const why = JSON.stringify(q[1].more);
  assert.ok(why.includes('Today it writes everything.') && why.includes('The issue does not say.'), why);
  assert.ok(!why.includes('Recommendation'), why);
  assert.ok(JSON.stringify(q[2].more).includes('Nobody asked for it.'));   // no recommendation: nothing is hidden
  assert.ok(JSON.stringify(q[3].more).includes('The list has it today.'));
});

test('no text of the brief is lost, and one written otherwise is shown whole', () => {
  const all = JSON.stringify(briefSections(BRIEF + '\n## Risks\n\nSlow export.\n'));
  for (const t of ['Pages of 50.', 'Starts at page 1.', 'src/list.js', 'Unit tests.', 'One file is gone.', 'Slow export.', 'Risks']) assert.ok(all.includes(t), t);
  assert.ok(JSON.stringify(briefSections('A word before.\n\n# Summary\nx\n')).includes('A word before.'));
  assert.deepEqual(briefSections('Just a text.\n\n## Plan\n\nDo it.\n'), []);
  assert.equal(briefQuestions(briefSections('# Summary\nx\n\n# Open questions\nNone.\n')[1].blocks), null);
});

test('the sections it knows are the ones the intake step is told to write', () => {
  const py = readFileSync(new URL('../../piper/linerun.py', import.meta.url), 'utf8').replace(/"\s*\n\s*"/g, '');
  const names = ['Summary', 'Requirements', 'Files expected to change', 'How it will be verified', 'Open questions', 'Notes'];
  for (const n of names) assert.ok(py.includes(n), n);
  assert.deepEqual(briefSections(names.map((n) => `## ${n}\n\nx\n`).join('\n')).filter((s) => !s.key), []);
  assert.match(py, /`Recommendation:`/);
});

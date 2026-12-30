import { test } from 'node:test';
import assert from 'node:assert/strict';
import './adminModules.js';

const { inGroups, notesFor, passwordCsv, whoCanGetPasswords } = await import(
  '../../admin/components/passwordList.js'
);

const names = (...list) => list.map((name) => ({ name }));
const answer = (group) => ({
  logins: group.map(({ name }) => ({ name, password: name + '-word' })),
  failed: [],
  chat_url: 'https://school.example',
});

test('a long roster is sent in groups and comes back as one list', async () => {
  const sent = [];
  const progress = [];
  const result = await inGroups(names('A', 'B', 'C', 'D', 'E'), 2, async (group) => {
    sent.push(group.length);
    return answer(group);
  }, (done) => progress.push(done));

  assert.deepEqual(sent, [2, 2, 1]);
  assert.deepEqual(progress, [0, 2, 4]);
  assert.deepEqual(result.logins.map((l) => l.name), ['A', 'B', 'C', 'D', 'E']);
  assert.equal(result.chat_url, 'https://school.example');
  assert.deepEqual(result.unfinished, []);
});

test('passwords made before an error are kept, and the rest is named', async () => {
  let calls = 0;
  const result = await inGroups(names('A', 'B', 'C'), 1, async (group) => {
    calls += 1;
    if (calls === 2) throw new Error('No connection');
    return answer(group);
  });

  assert.equal(calls, 2);
  assert.deepEqual(result.logins.map((l) => l.password), ['A-word']);
  assert.deepEqual(result.unfinished.map((s) => s.name), ['B', 'C']);
  assert.equal(result.error, 'No connection');
});

test('an error before anything was made is only an error', async () => {
  await assert.rejects(
    inGroups(names('A', 'B'), 1, async () => { throw new Error('Sign in again'); }),
    /Sign in again/
  );
});

test('the file has one line per student and survives commas and quotes', () => {
  const csv = passwordCsv([
    { name: 'Lee, "Sam"', grade_level: '4th', sign_in_name: 'sam@school.example', password: 'tigercloudpiano' },
  ], 'https://school.example');

  assert.deepEqual(csv.replace('\ufeff', '').split('\r\n'), [
    '"Student","Grade","Open","Email","Password"',
    '"Lee, ""Sam""","4th","https://school.example","sam@school.example","tigercloudpiano"',
    '',
  ]);
});

test('a name cannot run as a spreadsheet formula', () => {
  for (const name of ['=HYPERLINK("http://x")', '+1', '-1', '@SUM(A1)', '\t=1']) {
    const line = passwordCsv([{ name }], '').split('\r\n')[1];
    assert.ok(line.startsWith(`"'`), name);
  }
});

test('the notes say who has no new password and which devices stay signed in', () => {
  const notes = (result) => notesFor({ logins: [], failed: [], unfinished: [], ...result }).join('\n');

  assert.equal(notes({ logins: [{ name: 'A', signed_out: true }, { name: 'B', signed_out: null }] }), '');
  assert.match(notes({ logins: [{ name: 'A', signed_out: false }] }), /four weeks/);
  assert.match(notes({ failed: [{ email: 'b@x.example', error: 'Taken' }] }), /b@x\.example: Taken/);
  const stopped = notes({ unfinished: names('C', 'D'), error: 'No connection' });
  assert.match(stopped, /No connection/);
  assert.match(stopped, /C, D/);
});

test('passwords can be made for a grade, for everybody, or for the selected students', () => {
  const students = [
    { profile_id: '1', name: 'Zoe', grade_level: '9th', is_active: true, owui_user_id: 'z' },
    { profile_id: '2', name: 'Ben', grade_level: '4th', is_active: true, owui_user_id: '' },
    { profile_id: '3', name: 'Ana', grade_level: '4th', is_active: false, owui_user_id: 'a' },
    { profile_id: '4', name: 'Old', grade_level: '4th', is_active: false, owui_user_id: '' },
  ];
  const choices = whoCanGetPasswords(students, ['1', '4']);

  assert.deepEqual(choices.map((c) => [c.label, c.students.map((s) => s.name)]), [
    ['Selected students (1)', ['Zoe']],
    ['All students (3)', ['Ana', 'Ben', 'Zoe']],
    ['Grade 4th (2)', ['Ana', 'Ben']],
    ['Grade 9th (1)', ['Zoe']],
  ]);
  assert.equal(whoCanGetPasswords(students, [])[0].label, 'All students (3)');
});

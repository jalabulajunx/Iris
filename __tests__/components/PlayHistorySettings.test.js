import React from 'react';
import { act } from 'react-test-renderer';
import { render } from '../test-wrapper';
import PlayHistorySettings, { sourceLabel } from '../../src/js/components/PlayHistorySettings';
import md5 from '../../src/js/util/md5';
import { state as baseState } from '../state';

const mockState = {
  ...baseState,
  pusher: { ...baseState.pusher, connected: true },
  mopidy: { ...baseState.mopidy, host: 'nas.local' },
};
const mockDispatched = [];
let mockStatus = { state: 'idle' };

jest.mock('redux-persist', () => ({
  ...jest.requireActual('redux-persist'),
  persistReducer: jest.fn().mockImplementation((config, reducers) => reducers),
}));
jest.mock('react-redux', () => ({
  useSelector: jest.fn().mockImplementation((func) => func(mockState)),
  useDispatch: () => (action) => {
    mockDispatched.push(action);
    if (action.type !== 'PUSHER_REQUEST') return;
    if (action.method === 'get_play_history_import') {
      action.response_callback({
        import: mockStatus,
        history: {
          enabled: true,
          plays: 3,
          since: 1700000000000,
          imported: [{ source: 'subsonic:nas.local:4533:alice', tracks: 1647, plays: 2408 }],
        },
      });
    }
    if (action.method === 'start_play_history_import') {
      action.response_callback({ import: { state: 'running', phase: 'connecting' } });
    }
  },
  connect: jest.fn((fn) => fn()),
}));

const text = (node) => {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (Array.isArray(node)) return node.map(text).join('');
  return text(node.children);
};

beforeEach(() => {
  jest.useFakeTimers();
  mockDispatched.length = 0;
  mockStatus = { state: 'idle' };
});
afterEach(() => jest.useRealTimers());

describe('<PlayHistorySettings />', () => {
  it('labels sources', () => {
    expect(sourceLabel('subsonic:nas.local:4533:alice')).toBe('alice on nas.local:4533');
  });

  it('shows history and imports with a salted token, never the password', () => {
    let r;
    act(() => { r = render(<PlayHistorySettings />, { initialState: mockState }); });
    const out = text(r.toJSON());
    expect(out).toContain('3 plays recorded since');
    expect(out).toContain('Imported from alice on nas.local:4533: 1647 tracks, 2408 plays.');

    const input = (name) => r.root.find((n) => n.type === 'input' && n.props.name === name);
    expect(input('subsonic_url').props.value).toBe('http://nas.local:4533');
    act(() => { input('subsonic_username').props.onChange({ target: { value: ' alice ' } }); });
    act(() => { input('subsonic_password').props.onChange({ target: { value: 'pässword' } }); });

    const form = r.root.find((n) => n.type === 'form');
    act(() => { form.props.onSubmit({ preventDefault: () => {} }); });

    const start = mockDispatched.find((a) => a.method === 'start_play_history_import');
    expect(start.params.url).toBe('http://nas.local:4533');
    expect(start.params.username).toBe('alice');
    expect(start.params.salt).toMatch(/^[0-9a-f]{16}$/);
    expect(start.params.token).toBe(md5(`pässword${start.params.salt}`));
    expect(JSON.stringify(start.params)).not.toContain('pässword');
    // the password field is emptied once the import starts
    expect(input('subsonic_password').props.value).toBe('');
  });

  it('shows the result of a finished import', () => {
    mockStatus = {
      state: 'done', matched: 1647, unmatched: 28, plays: 2408,
      unmatched_examples: ['A - B (C)'],
    };
    let r;
    act(() => { r = render(<PlayHistorySettings />, { initialState: mockState }); });
    const out = text(r.toJSON());
    expect(out).toContain('Imported 1647 of 1675 played songs (2408 plays).');
    expect(out).toContain('28 not found in your library');
    expect(out).toContain('A - B (C)');
  });
});

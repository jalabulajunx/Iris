import React from 'react';
import { act } from 'react-test-renderer';
import { render } from '../test-wrapper';
import LibraryMixes from '../../src/js/views/Discover/LibraryMixes';
import { state as baseState } from '../state';

const ALBUM = 'local:album:md5:66fbea3593ba96a15a9d4188bebab50b';

const mockState = {
  ...baseState,
  pusher: { ...baseState.pusher, connected: true },
};

const mockDispatched = [];
const mockMixes = {
  seed: 'test',
  history: { enabled: true, plays: 42, since: 1700000000000 },
  rows: [
    { id: 'random_albums', type: 'album', uris: [ALBUM] },
    { id: 'rediscover', type: 'album', uris: [] },
    { id: 'on_repeat', type: 'track', uris: ['local:track:not-loaded'] },
    { id: 'never_played', type: 'album', uris: [ALBUM] },
  ],
};

jest.mock('react-dnd', () => ({
  ...jest.requireActual('react-dnd'),
  useDrag: () => [{}, jest.fn()],
  useDrop: () => [{}, jest.fn()],
}));
jest.mock('redux-persist', () => ({
  ...jest.requireActual('redux-persist'),
  persistReducer: jest.fn().mockImplementation((config, reducers) => reducers),
}));
jest.mock('react-redux', () => ({
  useSelector: jest.fn().mockImplementation((func) => func(mockState)),
  useDispatch: () => (action) => {
    mockDispatched.push(action);
    if (action.type === 'PUSHER_REQUEST' && action.method === 'get_library_mixes') {
      action.response_callback(mockMixes);
    }
  },
  connect: jest.fn((fn) => fn()),
}));

let consoleError;
afterEach(() => consoleError.mockRestore());

beforeEach(() => {
  consoleError = jest.spyOn(console, 'error');
  mockDispatched.length = 0;
  window.IntersectionObserver = jest.fn(() => ({
    observe: jest.fn(),
    unobserve: jest.fn(),
    disconnect: jest.fn(),
  }));
});

const text = (node) => {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (Array.isArray(node)) return node.map(text).join('');
  return text(node.children);
};

describe('<LibraryMixes />', () => {
  it('asks the server for today\'s rows and shows the non-empty ones', () => {
    let renderer;
    act(() => {
      renderer = render(<LibraryMixes />, { initialState: mockState });
    });
    const output = text(renderer.toJSON());

    const request = mockDispatched.find((a) => a.type === 'PUSHER_REQUEST');
    expect(request.method).toBe('get_library_mixes');
    expect(request.params.seed).toMatch(/^\d{4}-\d{2}-\d{2}:\d+$/);

    expect(output).toContain('Library mixes');
    expect(output).toContain('Random albums');
    expect(output).toContain('Never played');
    expect(output).toContain('On repeat');
    expect(output).not.toContain('Rediscover');
    expect(output).toContain('42 plays since');

    expect(consoleError).not.toHaveBeenCalled();

    const loads = mockDispatched.filter((a) => a.type === 'LOAD_ITEMS');
    expect(loads.map((a) => a.itemType).sort()).toEqual(['album', 'album', 'track']);
  });
});

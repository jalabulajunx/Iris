import { mergeTrackDetails } from '../../src/js/util/tracks';

describe('mergeTrackDetails', () => {
  it('keeps the playlist name when the lookup has none (radio streams)', () => {
    const item = { uri: 'http://radio.example/live', name: 'Radio Mirchi', type: 'track' };
    const full = [{ uri: 'http://radio.example/live', name: null, artists: [], length: null }];
    expect(mergeTrackDetails(item, full)).toEqual({
      uri: 'http://radio.example/live', name: 'Radio Mirchi', type: 'track', artists: [],
    });
  });
  it('prefers real values from the library', () => {
    const merged = mergeTrackDetails(
      { uri: 'local:track:a', name: 'a.flac' },
      [{ uri: 'local:track:a', name: 'Real Title', length: 200000 }],
    );
    expect(merged.name).toBe('Real Title');
    expect(merged.length).toBe(200000);
  });
  it('copes with a missing lookup result', () => {
    expect(mergeTrackDetails({ uri: 'x', name: 'X' }, undefined)).toEqual({ uri: 'x', name: 'X' });
    expect(mergeTrackDetails({ uri: 'x', name: 'X' }, [])).toEqual({ uri: 'x', name: 'X' });
  });
});

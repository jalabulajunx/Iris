import * as lastfm from '../../src/js/services/lastfm/actions';
import * as genius from '../../src/js/services/genius/actions';

// A radio stream as Mopidy returns it: no artists, no album
const radio = {
  uri: 'http://radio.example/live', name: 'Radio Mirchi', type: 'track', artists: [],
};

const state = {
  core: { items: { [radio.uri]: radio } },
  lastfm: { authorization: { name: 'someone' }, session_key: 'k' },
  genius: { authorization: 'x' },
  ui: {},
};

describe('tracks without an artist (radio streams)', () => {
  it('lastfm getTrack does not throw and tells the caller there is nothing', () => {
    const dispatch = jest.fn();
    const callback = jest.fn();
    expect(() => lastfm.getTrack(radio.uri, callback)(dispatch, () => state)).not.toThrow();
    expect(callback).toHaveBeenCalledWith(null);
    expect(dispatch).not.toHaveBeenCalled(); // no error popup
  });

  it('lastfm love and unlove report "no artists" instead of throwing', () => {
    const dispatch = jest.fn();
    expect(() => lastfm.loveTrack(radio.uri)(dispatch, () => state)).not.toThrow();
    expect(() => lastfm.unloveTrack(radio.uri)(dispatch, () => state)).not.toThrow();
    expect(dispatch).toHaveBeenCalledTimes(2);
    expect(JSON.stringify(dispatch.mock.calls)).toContain('Track has no artists');
  });

  it('lastfm scrobble does not throw', () => {
    expect(() => lastfm.scrobble(radio)(jest.fn(), () => state)).not.toThrow();
  });

  it('genius lyrics lookup skips quietly', () => {
    const dispatch = jest.fn();
    expect(() => genius.findTrackLyrics(radio.uri)(dispatch, () => state)).not.toThrow();
    expect(dispatch).not.toHaveBeenCalled();
  });
});

describe('MediaSession with a stream as the current track', () => {
  it('builds media metadata when album, artists and images are null', () => {
    const MediaSessionConnected = require('../../src/js/components/MediaSession').default;
    const MediaSession = MediaSessionConnected.WrappedComponent;
    const made = [];
    window.MediaMetadata = function MediaMetadata(data) { made.push(data); };
    Object.defineProperty(navigator, 'mediaSession', {
      value: { playbackState: 'none', setPositionState: jest.fn() },
      configurable: true,
    });
    const current_track = {
      uri: 'http://radio.example/live', name: null, album: null, artists: null, images: null,
    };
    const run = () => MediaSession.getDerivedStateFromProps(
      { current_track, stream_title: 'Song on air', play_state: 'playing', time_position: 0 },
      { audioRef: { current: null } },
    );
    expect(run).not.toThrow();
    expect(made[made.length - 1]).toMatchObject({
      title: 'Song on air', artist: 'Unknown artist', album: 'Unknown album',
    });
  });
});

/**
 * Merge a playlist's own track entry with the full track from a library
 * lookup. Only values the lookup actually has replace the playlist's: a radio
 * stream looked up without metadata comes back with name: null, and must keep
 * the name the playlist gave it (e.g. an M3U #EXTINF title).
 */
const mergeTrackDetails = (playlistTrack = {}, fullTracks = []) => {
  const full = (fullTracks && fullTracks.length) ? fullTracks[0] : {};
  const known = Object.fromEntries(
    Object.entries(full).filter(([, value]) => value !== null && value !== undefined),
  );
  return { ...playlistTrack, ...known };
};

export default mergeTrackDetails;
export { mergeTrackDetails };

import React, { useEffect, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { compact } from 'lodash';
import Header from '../../components/Header';
import Icon from '../../components/Icon';
import Button from '../../components/Button';
import Loader from '../../components/Loader';
import ErrorMessage from '../../components/ErrorMessage';
import TrackList from '../../components/TrackList';
import { Grid } from '../../components/Grid';
import { Dater } from '../../components/Dater';
import { i18n, I18n } from '../../locale';
import { request } from '../../services/pusher/actions';
import { loadItems } from '../../services/core/actions';
import { playURIs, enqueueURIs } from '../../services/mopidy/actions';
import { setWindowTitle } from '../../services/ui/actions';

// Rows in display order; the server decides what goes in them.
const ROWS = [
  { id: 'random_albums', icon: 'casino', reshuffles: true },
  { id: 'rediscover', icon: 'history' },
  { id: 'on_repeat', icon: 'repeat' },
  { id: 'recently_added', icon: 'new_releases' },
  { id: 'on_this_day', icon: 'event' },
  { id: 'forgotten_tracks', icon: 'restore' },
  { id: 'never_played', icon: 'explore', reshuffles: true },
];

const SHUFFLE_KEY = 'iris_library_mixes_shuffle';

const today = () => {
  const d = new Date();
  const pad = (n) => `${n}`.padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

// Rows stay the same all day; a row's Refresh bumps its own counter, kept for
// today only (e.g. { date: '2026-12-16', rows: { random_albums: 2 } }).
const readShuffles = () => {
  try {
    const saved = JSON.parse(window.localStorage.getItem(SHUFFLE_KEY));
    if (saved && saved.date === today() && saved.rows) return saved.rows;
  } catch (e) {
    // ignore unreadable storage
  }
  return {};
};

const writeShuffles = (rows) => {
  try {
    window.localStorage.setItem(SHUFFLE_KEY, JSON.stringify({ date: today(), rows }));
  } catch (e) {
    // private mode etc.
  }
};

const rowUri = (id) => `iris:library_mixes:${id}`;

const Row = ({ row, items, onRefresh, refreshing }) => {
  const dispatch = useDispatch();
  const title = i18n(`discover.library_mixes.${row.id}.title`);
  const from = { uri: rowUri(row.id), name: title, type: 'library_mix' };
  const entries = compact(row.uris.map((uri) => items[uri]));

  useEffect(() => {
    if (row.uris.length) dispatch(loadItems(row.type, row.uris));
  }, [row.uris.join(',')]);

  if (!row.uris.length) return null;

  const play = (shuffle = false) => dispatch(playURIs({ uris: row.uris, from, shuffle }));
  const enqueue = () => dispatch(enqueueURIs({ uris: row.uris, from }));

  return (
    <section className={`library-mixes__row library-mixes__row--${row.id}`}>
      <h4>
        <Icon name={row.icon} type="material" />
        {` ${title}`}
        <div className="actions-wrapper">
          {onRefresh && (
            <Button
              noHover
              working={refreshing}
              onClick={onRefresh}
              tracking={{ category: 'LibraryMixes', action: 'Refresh', label: row.id }}
            >
              <Icon name="refresh" />
              <I18n path="actions.refresh" />
            </Button>
          )}
          <Button
            type="primary"
            onClick={() => play(false)}
            tracking={{ category: 'LibraryMixes', action: 'Play', label: row.id }}
          >
            <I18n path="actions.play_all" />
          </Button>
          <Button
            onClick={() => play(true)}
            tracking={{ category: 'LibraryMixes', action: 'Shuffle', label: row.id }}
          >
            <I18n path="actions.shuffle_play" />
          </Button>
          <Button
            onClick={enqueue}
            tracking={{ category: 'LibraryMixes', action: 'Enqueue', label: row.id }}
          >
            <I18n path="actions.add_to_queue" />
          </Button>
        </div>
      </h4>
      <p className="library-mixes__description mid_grey-text">
        <I18n path={`discover.library_mixes.${row.id}.description`} />
      </p>
      {row.type === 'album' ? (
        <Grid items={entries} />
      ) : (
        <TrackList
          source={from}
          context={from}
          className="library-mixes__tracks"
          tracks={entries}
        />
      )}
    </section>
  );
};

const HistoryNote = ({ history }) => {
  if (!history) return null;
  if (!history.enabled) {
    return (
      <p className="library-mixes__history mid_grey-text">
        <I18n path="discover.library_mixes.history_off" />
      </p>
    );
  }
  if (!history.plays) {
    return (
      <p className="library-mixes__history mid_grey-text">
        <I18n path="discover.library_mixes.history_empty" />
      </p>
    );
  }
  return (
    <p className="library-mixes__history mid_grey-text">
      <I18n path="discover.library_mixes.history" count={history.plays} />
      {' '}
      <Dater type="date" data={history.since} />
    </p>
  );
};

const LibraryMixes = () => {
  const dispatch = useDispatch();
  const items = useSelector((state) => state.core.items);
  const connected = useSelector((state) => state.pusher.connected);
  const [shuffles, setShuffles] = useState(readShuffles());
  const [refreshing, setRefreshing] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [mixLoading, setMixLoading] = useState(false);
  const seed = today();
  const shufflesKey = JSON.stringify(shuffles);

  useEffect(() => {
    dispatch(setWindowTitle(i18n('discover.library_mixes.title')));
  }, []);

  useEffect(() => {
    if (!connected) return;
    setLoading(true);
    setError(null);
    dispatch(request(
      'get_library_mixes',
      { seed, row_seeds: shuffles },
      (response) => {
        setResult(response);
        setLoading(false);
        setRefreshing(null);
      },
      (err) => {
        setError(err);
        setLoading(false);
        setRefreshing(null);
      },
    ));
  }, [seed, shufflesKey, connected]);

  const refreshRow = (rowId) => {
    const next = { ...shuffles, [rowId]: (shuffles[rowId] || 0) + 1 };
    writeShuffles(next);
    setRefreshing(rowId);
    setShuffles(next);
  };

  const playMix = () => {
    setMixLoading(true);
    dispatch(request(
      'get_library_mix',
      { seed: `${seed}:${Date.now()}`, size: 50 },
      (response) => {
        setMixLoading(false);
        if (response?.uris?.length) {
          dispatch(playURIs({
            uris: response.uris,
            from: {
              uri: rowUri('library_mix'),
              name: i18n('discover.library_mixes.library_mix'),
              type: 'library_mix',
            },
          }));
        }
      },
      (err) => {
        setMixLoading(false);
        setError(err);
      },
    ));
  };

  const options = (
    <>
      <Button
        type="primary"
        noHover
        working={mixLoading}
        onClick={playMix}
        tracking={{ category: 'LibraryMixes', action: 'PlayMix' }}
      >
        <Icon name="play_arrow" />
        <I18n path="discover.library_mixes.library_mix" />
      </Button>
    </>
  );

  const rows = result?.rows || [];
  const visible = ROWS
    .map((def) => ({ ...def, ...(rows.find((r) => r.id === def.id) || { uris: [] }) }))
    .filter((row) => row.uris && row.uris.length);

  let body;
  if (error) {
    body = (
      <ErrorMessage type="library-mixes" title={i18n('discover.library_mixes.error')}>
        <p>{error.message || error.description || `${error}`}</p>
      </ErrorMessage>
    );
  } else if (loading && !result) {
    body = <Loader body loading />;
  } else if (result && !visible.length) {
    body = (
      <p className="library-mixes__empty mid_grey-text">
        <I18n path="discover.library_mixes.empty" />
      </p>
    );
  } else {
    body = visible.map((row) => (
      <Row
        key={row.id}
        row={row}
        items={items}
        onRefresh={row.reshuffles ? () => refreshRow(row.id) : null}
        refreshing={refreshing === row.id}
      />
    ));
  }

  return (
    <div className="view library-mixes-view">
      <Header options={options}>
        <Icon name="library_music" type="material" />
        <I18n path="discover.library_mixes.title" />
      </Header>
      <section className="content-wrapper library-mixes">
        <HistoryNote history={result?.history} />
        {body}
      </section>
    </div>
  );
};

export default LibraryMixes;

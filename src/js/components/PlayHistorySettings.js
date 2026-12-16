import React, { useEffect, useRef, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Button from './Button';
import { Dater } from './Dater';
import { I18n, i18n } from '../locale';
import { request } from '../services/pusher/actions';
import md5 from '../util/md5';

const POLL_MS = 2000;

const randomSalt = () => {
  const bytes = new Uint8Array(8);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
};

const sourceLabel = (source) => {
  // subsonic:<host>:<user>
  const parts = `${source}`.split(':');
  if (parts[0] !== 'subsonic' || parts.length < 3) return source;
  const user = parts[parts.length - 1];
  const host = parts.slice(1, -1).join(':');
  return i18n('settings.play_history.source', { user, host });
};

const Progress = ({ status }) => {
  if (!status || status.state === 'idle') return null;
  if (status.state === 'running') {
    const phase = status.phase === 'matching' ? 'matching' : (status.phase === 'albums' ? 'albums' : 'connecting');
    return (
      <div className="description play-history__progress">
        <I18n
          path={`settings.play_history.progress.${phase}`}
          done={status.done || 0}
          total={status.total || 0}
        />
      </div>
    );
  }
  if (status.state === 'error') {
    return (
      <div className="description play-history__error red-text">
        {status.message}
      </div>
    );
  }
  return (
    <div className="description play-history__done">
      <I18n
        path="settings.play_history.done"
        matched={status.matched}
        songs={(status.matched || 0) + (status.unmatched || 0)}
        plays={status.plays}
      />
      {status.unmatched > 0 && (
        <details>
          <summary>
            <I18n path="settings.play_history.not_found" count={status.unmatched} />
          </summary>
          <ul>
            {(status.unmatched_examples || []).map((line) => <li key={line}>{line}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
};

const PlayHistorySettings = () => {
  const dispatch = useDispatch();
  const host = useSelector((state) => state.mopidy.host);
  const connected = useSelector((state) => state.pusher.connected);
  const [url, setUrl] = useState(host ? `http://${host}:4533` : '');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [history, setHistory] = useState(null);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);
  const timer = useRef(null);

  const poll = () => {
    dispatch(request(
      'get_play_history_import',
      {},
      (response) => {
        setHistory(response.history);
        setStatus(response.import);
        clearTimeout(timer.current);
        if (response.import && response.import.state === 'running') {
          timer.current = setTimeout(poll, POLL_MS);
        }
      },
      (err) => setError(err.message || `${err}`),
    ));
  };

  useEffect(() => {
    if (connected) poll();
    return () => clearTimeout(timer.current);
  }, [connected]);

  const startImport = (e) => {
    if (e) e.preventDefault();
    setError(null);
    const salt = randomSalt();
    dispatch(request(
      'start_play_history_import',
      {
        url: url.trim(),
        username: username.trim(),
        salt,
        // The password stays here: only md5(password + salt) is sent
        token: password ? md5(password + salt) : '',
      },
      (response) => {
        setPassword('');
        setStatus(response.import);
        timer.current = setTimeout(poll, POLL_MS);
      },
      (err) => setError(err.message || `${err}`),
    ));
  };

  const removeSource = (source) => {
    dispatch(request(
      'clear_imported_play_history',
      { source },
      (response) => setHistory(response.history),
      (err) => setError(err.message || `${err}`),
    ));
  };

  if (history && !history.enabled) {
    return (
      <div className="field">
        <div className="name"><I18n path="settings.play_history.label" /></div>
        <div className="input">
          <div className="description"><I18n path="settings.play_history.off" /></div>
        </div>
      </div>
    );
  }

  const running = status && status.state === 'running';

  return (
    <>
      <div className="field">
        <div className="name"><I18n path="settings.play_history.label" /></div>
        <div className="input">
          <div className="text play-history__summary">
            {history && history.plays > 0 ? (
              <>
                <I18n path="settings.play_history.recorded" count={history.plays} />
                {' '}
                <Dater type="date" data={history.since} />
              </>
            ) : (
              <I18n path="settings.play_history.recorded_none" />
            )}
          </div>
          {(history?.imported || []).map((item) => (
            <div className="play-history__source" key={item.source}>
              <I18n
                path="settings.play_history.imported"
                source={sourceLabel(item.source)}
                tracks={item.tracks}
                plays={item.plays}
              />
              {' '}
              <Button
                type="destructive"
                size="tiny"
                discrete
                disabled={running}
                onClick={() => removeSource(item.source)}
                tracking={{ category: 'PlayHistory', action: 'RemoveImport' }}
              >
                <I18n path="actions.remove" />
              </Button>
            </div>
          ))}
          <div className="description">
            <I18n path="settings.play_history.description" />
          </div>
        </div>
      </div>

      <form className="field play-history__import" onSubmit={startImport}>
        <div className="name"><I18n path="settings.play_history.import.label" /></div>
        <div className="input">
          <input
            type="text"
            name="subsonic_url"
            placeholder="http://navidrome.local:4533"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <input
            type="text"
            name="subsonic_username"
            autoComplete="username"
            placeholder={i18n('settings.play_history.import.username')}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          <input
            type="password"
            name="subsonic_password"
            autoComplete="current-password"
            placeholder={i18n('settings.play_history.import.password')}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <Button
            type="primary"
            submit
            working={running}
            disabled={running || !url || !username || !password}
            tracking={{ category: 'PlayHistory', action: 'Import' }}
          >
            <I18n path="settings.play_history.import.button" />
          </Button>
          <Progress status={status} />
          {error && <div className="description red-text">{error}</div>}
          <div className="description">
            <I18n path="settings.play_history.import.description" />
          </div>
        </div>
      </form>
    </>
  );
};

export default PlayHistorySettings;
export { PlayHistorySettings, sourceLabel };

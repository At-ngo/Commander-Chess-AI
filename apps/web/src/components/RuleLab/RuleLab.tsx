import { useEffect, useState } from 'react';
import { Board } from '../Board/Board';
import type { Language } from '../../i18n';
import { pieceGuides, ruleActionLabels, ruleLabCopy, ruleResultLabels } from '../../i18n/ruleLab';
import { apiClient, ApiError } from '../../services/apiClient';
import type { PieceState, PieceType, Side } from '../../types';
import type { RuleAction, RuleCatalogue, RuleSession, RuleVerdict } from '../../types/ruleLab';
import { PIECE_ENGLISH_NAMES, PIECE_VIETNAMESE_NAMES } from '../../utils/assets';
import { formatCoordinateNotation } from '../../utils/coordinates';
import styles from './RuleLab.module.css';

const symbols = { MOVE: '·', CAPTURE_REPLACE: '×', CAPTURE_STAND: '◎', BOARD: '↑', DEPLOY: '↓', STACK_MOVE: '↑' };
const legend = [
  ['·', 'move'], ['×', 'capture'], ['◎', 'bombard'], ['↑', 'board'], ['↓', 'deploy'],
] as const;

export function RuleLab({ lang }: { lang: Language }) {
  const copy = ruleLabCopy[lang];
  const [catalogue, setCatalogue] = useState<RuleCatalogue | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [reload, setReload] = useState(0);
  const [scenarioId, setScenarioId] = useState('');
  const [startSide, setStartSide] = useState<Side>('RED');
  const [preferredKind, setPreferredKind] = useState<PieceType>('COMMANDER');
  const names = lang === 'vi' ? PIECE_VIETNAMESE_NAMES : PIECE_ENGLISH_NAMES;

  useEffect(() => {
    const controller = new AbortController();
    apiClient.getRuleCatalogue(controller.signal).then(setCatalogue).catch(() => {
      if (!controller.signal.aborted) setLoadError(true);
    });
    return () => controller.abort();
  }, [reload]);

  const kinds = Object.keys(pieceGuides) as PieceType[];
  const groups = [preferredKind, ...kinds.filter((kind) => kind !== preferredKind)];

  return (
    <section className={styles.lab} aria-labelledby="rule-lab-title">
      <header className={styles.header}>
        <div>
          <h3 id="rule-lab-title">{copy.title}</h3>
          <p>{copy.intro}</p>
        </div>
        {catalogue && <small>{copy.engine} <code>{catalogue.engine_version}</code></small>}
      </header>
      {loadError && (
        <div className={styles.error} role="alert">
          {copy.unavailable}{' '}
          <button type="button" className="btn btn-secondary" onClick={() => {
            setLoadError(false);
            setReload(reload + 1);
          }}>{copy.retry}</button>
        </div>
      )}
      {!catalogue && !loadError && <p role="status">{copy.loading}</p>}
      {catalogue && (
        <>
          <label className={styles.field}>
            {copy.scenario}
            <select value={scenarioId} onChange={(event) => setScenarioId(event.target.value)}>
              <option value="">{copy.standard}</option>
              {groups.map((kind) => (
                <optgroup label={names[kind]} key={kind}>
                  {catalogue.scenarios.filter((caseItem) => caseItem.piece_type === kind).map((caseItem) => (
                    <option value={caseItem.id} key={caseItem.id}>{caseItem.title[lang]}</option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          <RulePosition
            key={`${scenarioId}:${startSide}`}
            lang={lang}
            scenarioId={scenarioId || null}
            startSide={startSide}
            onStartSideChange={setStartSide}
            onSelectKind={setPreferredKind}
          />
        </>
      )}
    </section>
  );
}

interface RulePositionProps {
  lang: Language;
  scenarioId: string | null;
  startSide: Side;
  onStartSideChange: (side: Side) => void;
  onSelectKind: (kind: PieceType) => void;
}

function RulePosition({ lang, scenarioId, startSide, onStartSideChange, onSelectKind }: RulePositionProps) {
  const copy = ruleLabCopy[lang];
  const locale = lang === 'vi' ? 0 : 1;
  const names = lang === 'vi' ? PIECE_VIETNAMESE_NAMES : PIECE_ENGLISH_NAMES;
  const [session, setSession] = useState<RuleSession | null>(null);
  const [viewSide, setViewSide] = useState(startSide);
  const [selection, setSelection] = useState('');
  const [verdict, setVerdict] = useState<RuleVerdict | null>(null);
  const [choice, setChoice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<'load' | 'action' | 'expired' | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    apiClient.openRuleSession(scenarioId, startSide, controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      setSession(next);
      setViewSide(next.side_to_move);
      setSelection(next.probe?.piece_id ?? '');
    }).catch(() => {
      if (!controller.signal.aborted) setError('load');
    });
    return () => controller.abort();
  }, [scenarioId, startSide, reload]);

  function reopen() {
    setSession(null);
    setError(null);
    setVerdict(null);
    setChoice(null);
    setReload(reload + 1);
  }

  function requestFailed(cause: unknown) {
    setError(cause instanceof ApiError && ['RULE_SESSION_EXPIRED', 'RULE_SESSION_CHANGED'].includes(cause.code)
      ? 'expired' : 'action');
  }

  async function reset() {
    if (!session || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await apiClient.resetRuleSession(session);
      setSession(next);
      setViewSide(next.side_to_move);
      setSelection(next.probe?.piece_id ?? '');
      setVerdict(null);
      setChoice(null);
    } catch (cause) {
      requestFailed(cause);
    } finally {
      setBusy(false);
    }
  }

  async function tryAction(action: RuleAction) {
    if (!session || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await apiClient.tryRuleAction(session, action.action_id);
      setSession(next.session);
      setVerdict(next.verdict);
      setChoice(null);
    } catch (cause) {
      requestFailed(cause);
    } finally {
      setBusy(false);
    }
  }

  function selectPiece(piece: PieceState) {
    setViewSide(piece.side);
    setSelection(piece.piece_id);
    onSelectKind(piece.type);
    setChoice(null);
  }

  if (!session) {
    return error === 'load' ? (
      <div className={styles.error} role="alert">
        {copy.unavailable}{' '}
        <button type="button" className="btn btn-secondary" onClick={reopen}>{copy.retry}</button>
      </div>
    ) : <p role="status">{copy.loading}</p>;
  }

  const roster = session.pieces.filter((piece) => piece.side === viewSide);
  const piece = roster.find((unit) => unit.piece_id === selection)
    ?? roster.find((unit) => unit.type === 'COMMANDER') ?? roster[0];
  const isPieceTurn = piece?.side === session.side_to_move;
  const legal = session.legal_actions.filter((action) => action.piece_id === piece?.piece_id);
  const probe = session.probe;
  const comparison = session.expected;
  const pieceIds = new Map(session.pieces.map((unit) => [unit.piece_id, unit]));
  const endTurn = session.legal_actions.find((action) => action.action_type === 'END_TURN');
  const controlsDisabled = busy || error === 'expired';

  const sideName = (side: Side) => side === 'RED' ? copy.red : copy.blue;
  const formatPiece = (unit: PieceState) =>
    `${names[unit.type]} ${formatCoordinateNotation(unit.position)}${unit.is_hero ? ` · ${copy.hero}` : ''}`;

  function actionText(action: RuleAction) {
    const label = ruleActionLabels[action.operation]?.[locale] ?? action.operation;
    if (action.action_type === 'END_TURN') return label;
    const actor = pieceIds.get(action.piece_id);
    const cargo = actor?.carrying_piece_ids.length && ['move', 'capture'].includes(action.operation)
      ? ` · ${action.carry_cargo ? copy.withCargo : copy.withoutCargo}` : '';
    return `${label} ${formatCoordinateNotation(action.to_pos)}${cargo}`;
  }

  const byDestination = new Map<string, RuleAction[]>();
  for (const action of legal) {
    const key = formatCoordinateNotation(action.to_pos);
    byDestination.set(key, [...(byDestination.get(key) ?? []), action]);
  }
  if (probe && probe.piece_id === piece?.piece_id) {
    const key = formatCoordinateNotation(probe.to_pos);
    const options = byDestination.get(key) ?? [];
    const sameAction = options.findIndex((action) =>
      action.operation === probe.operation && action.carry_cargo === probe.carry_cargo &&
      action.target_piece_id === probe.target_piece_id);
    if (sameAction >= 0) options[sameAction] = probe;
    else options.push(probe);
    byDestination.set(key, options);
  }
  const targets = Array.from(byDestination, ([key, actions]) => {
    const first = actions[0];
    const isProbe = first.action_id === 'probe';
    return {
      position: first.to_pos,
      label: actions.length > 1 ? `${copy.more} ${key}` : actionText(first),
      symbol: actions.length > 1 ? '+' : isProbe && !comparison?.accepted
        ? '!' : symbols[first.action_type as keyof typeof symbols] ?? '·',
      activate: () => {
        if (controlsDisabled) return;
        if (actions.length > 1) setChoice(key);
        else void tryAction(first);
      },
    };
  });
  const shownActions = choice ? byDestination.get(choice) ?? [] : Array.from(byDestination.values()).flat();
  const relationships = session.pieces.filter((unit) => unit.carrying_piece_ids.length > 0);

  return (
    <>
      <div className={styles.toolbar}>
        <label className={styles.field}>
          {copy.side}
          <select value={viewSide} disabled={busy} onChange={(event) => {
            const side = event.target.value as Side;
            if (!scenarioId && side !== startSide && session.state_version === 1) {
              onStartSideChange(side);
            } else {
              setViewSide(side);
              setSelection('');
              setChoice(null);
            }
          }}>
            <option value="RED">{copy.red}</option>
            <option value="BLUE">{copy.blue}</option>
          </select>
        </label>
        <label className={styles.field}>
          {copy.piece}
          <select value={piece?.piece_id ?? ''} disabled={busy || !roster.length} onChange={(event) => {
            const unit = pieceIds.get(event.target.value);
            if (unit) selectPiece(unit);
          }}>
            {!roster.length && <option value="">{copy.none}</option>}
            {roster.map((unit) => (
              <option key={unit.piece_id} value={unit.piece_id}>
                {formatPiece(unit)}{unit.carried_by_id ? ` · ${copy.carriedBy} ${names[pieceIds.get(unit.carried_by_id)!.type]}` : ''}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="btn btn-secondary" onClick={reset} disabled={controlsDisabled}>
          {copy.reset}
        </button>
      </div>

      <div className={styles.layout}>
        <div className={styles.boardColumn}>
          <div className={styles.turn} role="status">
            {copy.turn} {session.turn_index} · {sideName(session.side_to_move)}
            {session.terminal && ` · ${ruleResultLabels[session.terminal]?.[locale] ?? session.terminal}`}
            {session.terminal && ` · ${session.winner ? `${copy.winner} ${sideName(session.winner)}` : copy.draw}`}
          </div>
          <Board pieces={session.pieces} selectedPieceId={piece?.piece_id ?? null}
            onSelectPiece={(unit) => { if (!busy) selectPiece(unit); }} testTargets={targets}
            flipped={viewSide === 'BLUE'} lang={lang} />
          <ul className={styles.legend} aria-label={copy.legend}>
            {legend.map(([symbol, operation]) => (
              <li key={operation}><b aria-hidden="true">{symbol}</b> {ruleActionLabels[operation][locale]}</li>
            ))}
            <li><b aria-hidden="true">!</b> {copy.probe}</li>
          </ul>
        </div>
        <div className={styles.inspector}>
          {piece && (
            <div>
              <h4>{formatPiece(piece)}</h4>
              <p>{pieceGuides[piece.type][locale]}</p>
            </div>
          )}
          {comparison && (
            <div className={styles.expectation}>
              <h4>{copy.expected}</h4>
              <p>
                {comparison.accepted ? copy.legal : copy.forbidden}
                {comparison.code && ` · ${ruleResultLabels[comparison.code]?.[locale] ?? comparison.code}`}
                {comparison.terminal && ` · ${ruleResultLabels[comparison.terminal]?.[locale]}`}
                {comparison.event && ` · ${ruleResultLabels[comparison.event]?.[locale]}`}
              </p>
              {probe && (
                <button type="button" className="btn btn-primary" disabled={controlsDisabled}
                  onClick={() => void tryAction(probe)}>
                  {copy.try} · {actionText(probe)}
                </button>
              )}
            </div>
          )}
          {busy && <p role="status">{copy.examining}</p>}
          {error && (
            <div className={styles.error} role="alert">
              {error === 'expired' ? copy.expired : copy.actionError}{' '}
              <button type="button" className="btn btn-secondary" onClick={reopen}>{copy.reopen}</button>
            </div>
          )}
          {verdict && (
            <div className={styles.result} role="status">
              <h4>{copy.actual}</h4>
              <p><strong>{verdict.accepted ? copy.legal : copy.forbidden}</strong>
                {' · '}{verdict.generated ? copy.generated : copy.omitted}</p>
              <p>{(lang === 'vi' && verdict.reason) || ruleResultLabels[verdict.code]?.[locale] || verdict.reason}</p>
              <code>{verdict.code}</code>
              {verdict.matches !== null && (
                <p className={verdict.matches ? styles.match : styles.mismatch}>
                  {verdict.matches ? copy.matches : copy.mismatch}
                </p>
              )}
              {verdict.removed.length > 0 &&
                <p>{copy.removed} · {verdict.removed.map((unit) => `${names[unit.type]} ${sideName(unit.side)}`).join(', ')}</p>}
              {Array.from(new Set(verdict.events)).filter((event) => ruleResultLabels[event]).map((event) => (
                <p key={event}>{ruleResultLabels[event][locale]}</p>
              ))}
            </div>
          )}
          {relationships.length > 0 && (
            <div>
              <h4>{copy.transports}</h4>
              <ul className={styles.relationships}>
                {relationships.map((unit) => (
                  <li key={unit.piece_id}>
                    {formatPiece(unit)} ({sideName(unit.side)}) · {copy.cargo}{' '}
                    {unit.carrying_piece_ids.map((id) => names[pieceIds.get(id)!.type]).join(', ')}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <h4>{choice ? `${copy.chooseAction} ${choice}` : copy.actions}</h4>
            {choice && <button type="button" className={styles.textButton} onClick={() => setChoice(null)}>{copy.allActions}</button>}
            {!shownActions.length && !session.terminal && <p>{isPieceTurn ? copy.noActions : copy.otherTurn}</p>}
            {shownActions.length > 0 && (
              <ul className={styles.actions}>
                {shownActions.map((action) => (
                  <li key={action.action_id}>
                    <button type="button" disabled={controlsDisabled} onClick={() => void tryAction(action)}>
                      {action.action_id === 'probe' ? `${copy.probe} · ` : ''}{actionText(action)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {endTurn && <button type="button" className="btn btn-secondary" disabled={controlsDisabled}
              onClick={() => void tryAction(endTurn)}>{actionText(endTurn)}</button>}
          </div>
        </div>
      </div>
    </>
  );
}

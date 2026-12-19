import React, { useState, useEffect, useMemo, useRef } from 'react';
import { Header } from './components/Header/Header';
import { Home } from './components/Home/Home';
import { Board } from './components/Board/Board';
import { RuleLab } from './components/RuleLab/RuleLab';
import { CompoundControlBar } from './components/Board/CompoundControlBar';
import { PieceDetail } from './components/PieceDetail/PieceDetail';
import { MoveHistory } from './components/MoveHistory/MoveHistory';
import { CapturedPieces } from './components/CapturedPieces/CapturedPieces';
import { GameAnalysisRecord } from './components/GameAnalysisRecord/GameAnalysisRecord';
import { Statistics } from './components/Statistics/Statistics';
import { GameOverModal } from './components/GameOverModal/GameOverModal';
import { ConfirmModal } from './components/ConfirmModal/ConfirmModal';
import {
  PieceState,
  Side,
  LegalAction,
  MoveRecord,
  MatchSnapshot,
  GameStatus,
  GameResult,
  GameMode,
  ActiveCompoundState,
  GameStateDTO,
  ActionType,
  TerminationReason,
} from './types';
import { getInitialPieces } from './utils/initialBoard';
import {
  getRootCarrier,
} from './services/mockGameService';
import { apiClient, ApiError } from './services/apiClient';
import { formatFullMatchNotation, formatMovesAsAiJsonRecord } from './utils/recordAnalyzer';
import { gameRuleText } from './i18n/gameRules';
import { Language, translations } from './i18n';
import styles from './App.module.css';

async function getReadyAgentIds(): Promise<string[]> {
  const { agents } = await apiClient.getAgents();
  return agents.filter((agent) => agent.status === 'READY').map((agent) => agent.agent_id);
}

function normalizePieces(raw: PieceState[]): PieceState[] {
  const posFixed = raw.map((p) => {
    if (p.is_alive && p.carried_by_id) {
      const root = getRootCarrier(p, raw);
      return { ...p, position: { ...root.position } };
    }
    return p;
  });
  return posFixed.map((p) => ({
    ...p,
    carrying_piece_ids: posFixed
      .filter((other) => other.is_alive && other.carried_by_id === p.piece_id)
      .map((other) => other.piece_id),
  }));
}

function extractCompoundState(
  gs: GameStateDTO,
  normalizedPieces: PieceState[]
): ActiveCompoundState | null {
  if (gs.turn_phase !== 'STACK_ACTIVE') return null;
  const originPos = gs.compound_origin ? { ...gs.compound_origin } : { x: 0, y: 0 };
  const memberIds =
    gs.compound_member_ids && gs.compound_member_ids.length > 0
      ? [...gs.compound_member_ids]
      : normalizedPieces
          .filter(
            (p) =>
              p.is_alive &&
              p.side === gs.side_to_move &&
              p.position.x === originPos.x &&
              p.position.y === originPos.y
          )
          .map((p) => p.piece_id);
  const movedPieceIds = gs.compound_moved_piece_ids ? [...gs.compound_moved_piece_ids] : [];
  return {
    originPos,
    memberIds,
    movedPieceIds,
    actionCount: movedPieceIds.length,
  };
}

function clonePiecesSnapshot(list: PieceState[]): PieceState[] {
  return list.map((p) => ({
    ...p,
    position: { ...p.position },
    carrying_piece_ids: [...(p.carrying_piece_ids || [])],
  }));
}

function cloneCompoundSnapshot(
  compound: ActiveCompoundState | null
): ActiveCompoundState | null {
  if (!compound) return null;
  return {
    originPos: { ...compound.originPos },
    memberIds: [...compound.memberIds],
    movedPieceIds: [...compound.movedPieceIds],
    actionCount: compound.actionCount,
  };
}

function buildInitialSnapshot(initialPieces: PieceState[]): MatchSnapshot {
  return {
    snapshotIndex: 0,
    pieces: clonePiecesSnapshot(initialPieces),
    scores: { RED: 0, BLUE: 0 },
    capturedPieces: [],
    sideToMove: 'RED',
    lastMove: null,
    activeCompound: null,
    movesCount: 0,
  };
}

function buildGameResultFromDTO(
  gs: GameStateDTO,
  nextMoves: MoveRecord[],
  durationSeconds: number,
  fallbackScores: { RED: number; BLUE: number },
  fallbackWinnerSide: Side
): GameResult {
  const rawWinner = gs.result?.winner;
  const winnerValue: Side | 'DRAW' =
    rawWinner === 'RED' || rawWinner === 'BLUE' || rawWinner === 'DRAW'
      ? rawWinner
      : fallbackWinnerSide;
  const reasonValue: TerminationReason =
    gs.result?.reason || (winnerValue === 'DRAW' ? 'STALEMATE' : 'CHECKMATE');
  return {
    winner: winnerValue,
    reason: reasonValue,
    final_scores: gs.result?.final_scores || gs.scores || fallbackScores,
    total_turns: Math.max(1, Math.ceil(nextMoves.length / 2)),
    total_moves: nextMoves.length,
    duration_seconds: durationSeconds,
    captured_commander_side:
      reasonValue === 'COMMANDER_CAPTURED' && winnerValue !== 'DRAW'
        ? winnerValue === 'BLUE'
          ? 'RED'
          : 'BLUE'
        : null,
  };
}

export const App: React.FC = () => {
  // Language Preference with LocalStorage persistence
  const [lang, setLang] = useState<Language>(() => {
    const saved = localStorage.getItem('commander_chess_lang');
    return saved === 'en' || saved === 'vi' ? saved : 'vi';
  });

  // Default to 'home' as per CR-003 requirements
  const [activeTab, setActiveTab] = useState<string>('home');
  const [gameMode, setGameMode] = useState<GameMode>('HUMAN_VS_AI');
  const [isAiThinking, setIsAiThinking] = useState<boolean>(false);
  const [aiDecisionFailed, setAiDecisionFailed] = useState(false);
  const [pieces, setPieces] = useState<PieceState[]>(() => getInitialPieces());
  const [selectedPieceId, setSelectedPieceId] = useState<string | null>(null);
  const [sideToMove, setSideToMove] = useState<Side>('RED');
  const [scores, setScores] = useState<{ RED: number; BLUE: number }>({ RED: 0, BLUE: 0 });
  const [moves, setMoves] = useState<MoveRecord[]>([]);
  const [capturedPieces, setCapturedPieces] = useState<PieceState[]>([]);
  const [status, setStatus] = useState<GameStatus>('IN_PROGRESS');
  const [gameResult, setGameResult] = useState<GameResult | null>(null);
  const [isGameOverModalOpen, setIsGameOverModalOpen] = useState<boolean>(false);
  const [confirmModalType, setConfirmModalType] = useState<'NEW_GAME' | 'RESIGN' | 'DRAW' | null>(null);
  const [matchSeconds, setMatchSeconds] = useState<number>(0);
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [gameSessionId, setGameSessionId] = useState<string | null>(null);
  const [stateVersion, setStateVersion] = useState<number>(1);
  const [matchSnapshots, setMatchSnapshots] = useState<MatchSnapshot[]>(() => [
    buildInitialSnapshot(getInitialPieces()),
  ]);
  const [reviewIndex, setReviewIndex] = useState<number | null>(null);
  const [boardFlipped, setBoardFlipped] = useState<boolean>(false);

  // Agent Selection and AI vs AI Spectator states
  const [humanSide, setHumanSide] = useState<Side>('RED');
  const [opponentAgentId, setOpponentAgentId] = useState<string>('RULE_BASED_AGENT');
  const [readyAgentIds, setReadyAgentIds] = useState<string[]>([]);
  const [redAgentId, setRedAgentId] = useState<string>('RULE_BASED_AGENT');
  const [blueAgentId, setBlueAgentId] = useState<string>('HEURISTIC_AGENT');
  const [isAiVsAiPlaying, setIsAiVsAiPlaying] = useState<boolean>(false);
  const [aiVsAiSpeedMs, setAiVsAiSpeedMs] = useState<number>(1000);
  const [aiVsAiTimeBudgetMs, setAiVsAiTimeBudgetMs] = useState<number | null>(1000);
  const [copyNotification, setCopyNotification] = useState<string | null>(null);
  const [analysisPreloadText, setAnalysisPreloadText] = useState<string>('');

  const stateVersionRef = useRef<number>(1);
  const gameSessionIdRef = useRef<string | null>(null);
  const resetNonceRef = useRef<number>(0);
  const piecesRef = useRef<PieceState[]>(pieces);
  piecesRef.current = pieces;
  const scoresRef = useRef<{ RED: number; BLUE: number }>(scores);
  scoresRef.current = scores;
  const movesRef = useRef<MoveRecord[]>(moves);
  movesRef.current = moves;
  const capturedPiecesRef = useRef<PieceState[]>(capturedPieces);
  capturedPiecesRef.current = capturedPieces;
  const matchSnapshotsRef = useRef<MatchSnapshot[]>(matchSnapshots);
  matchSnapshotsRef.current = matchSnapshots;

  const [serverActions, setServerActions] = useState<LegalAction[]>([]);
  const syncStateVersion = (newVersion: number, actions: LegalAction[]) => {
    setServerActions(actions);
    stateVersionRef.current = newVersion;
    setStateVersion(newVersion);
  };

  const syncGameSessionId = (newSessionId: string | null) => {
    gameSessionIdRef.current = newSessionId;
    setGameSessionId(newSessionId);
  };

  const appendMatchSnapshot = (snapData: Omit<MatchSnapshot, 'snapshotIndex'>) => {
    const nextList: MatchSnapshot[] = [
      ...matchSnapshotsRef.current,
      {
        snapshotIndex: matchSnapshotsRef.current.length,
        pieces: clonePiecesSnapshot(snapData.pieces),
        scores: { ...snapData.scores },
        capturedPieces: clonePiecesSnapshot(snapData.capturedPieces),
        sideToMove: snapData.sideToMove,
        lastMove: snapData.lastMove,
        activeCompound: cloneCompoundSnapshot(snapData.activeCompound),
        movesCount: snapData.movesCount,
      },
    ];
    matchSnapshotsRef.current = nextList;
    setMatchSnapshots(nextList);
    setReviewIndex(null);
  };

  const [activeCompound, setActiveCompound] = useState<ActiveCompoundState | null>(null);
  const [carryCargoWithMovement, setCarryCargoWithMovement] = useState<boolean>(true);

  const maxSnapshotIndex = Math.max(0, matchSnapshots.length - 1);
  const effectiveSnapshotIndex =
    reviewIndex === null ? maxSnapshotIndex : Math.min(Math.max(0, reviewIndex), maxSnapshotIndex);
  const isReviewingPast = reviewIndex !== null && reviewIndex < maxSnapshotIndex;
  const displayedSnapshot =
    matchSnapshots[effectiveSnapshotIndex] || matchSnapshots[maxSnapshotIndex];
  const displayedPieces = isReviewingPast ? displayedSnapshot.pieces : pieces;
  const displayedScores = isReviewingPast ? displayedSnapshot.scores : scores;
  const displayedCapturedPieces = isReviewingPast
    ? displayedSnapshot.capturedPieces
    : capturedPieces;
  const displayedLastMove = isReviewingPast
    ? displayedSnapshot.lastMove
    : moves.length > 0
    ? moves[moves.length - 1]
    : null;
  const displayedActiveCompound = isReviewingPast
    ? displayedSnapshot.activeCompound
    : activeCompound;
  const displayedSideToMove = isReviewingPast ? displayedSnapshot.sideToMove : sideToMove;

  const handleNavigateSnapshot = (targetIdx: number | null) => {
    const returningLive = targetIdx === null || targetIdx >= maxSnapshotIndex;
    if (returningLive) {
      if (isReviewingPast) {
        setSelectedPieceId(null);
      }
      setReviewIndex(null);
    } else {
      setReviewIndex(Math.max(0, targetIdx));
    }
    setCarryCargoWithMovement(true);
  };

  const t = translations[lang];

  const knownAgents = [
    { id: 'RULE_BASED_AGENT', label: t.game.agentRuleBased },
    { id: 'HEURISTIC_AGENT', label: t.game.agentHeuristic },
    { id: 'RANDOM_AGENT', label: t.game.agentRandom },
    { id: 'MINIMAX_AGENT', label: t.game.agentMinimax },
    { id: 'ALPHA_BETA_AGENT', label: t.game.agentAlphaBeta },
    { id: 'ALPHA_BETA_D3_AGENT', label: t.game.agentAlphaBetaD3 },
    { id: 'ALPHA_BETA_D6_AGENT', label: t.game.agentAlphaBetaD6 },
  ];
  const agentOptions = knownAgents.filter(({ id }) => readyAgentIds.includes(id));

  const getAgentDisplayName = (agentId: string) =>
    agentOptions.find(({ id }) => id === agentId)?.label ?? agentId;

  useEffect(() => {
    localStorage.setItem('commander_chess_lang', lang);
  }, [lang]);

  // Probe FastAPI Backend and establish active game session
  useEffect(() => {
    let isMounted = true;
    const probe = async () => {
      try {
        const [res, ready] = await Promise.all([apiClient.checkHealth(), getReadyAgentIds()]);
        if (res.status === 'ok' && isMounted) {
          setReadyAgentIds(ready);
          const requested = new URLSearchParams(window.location.search).get('opponent');
          const chosen = knownAgents.find(({ id }) => id === requested && ready.includes(id))?.id;
          const session = await apiClient.createGame({
            mode: 'HUMAN_VS_AI',
            player_side: 'RED',
            blue_agent_id: chosen ?? 'RULE_BASED_AGENT',
          });
          if (isMounted && gameSessionIdRef.current === null && resetNonceRef.current === 0) {
            if (chosen) {
              setOpponentAgentId(chosen);
              setActiveTab('play');
            }
            setBackendOnline(true);
            syncGameSessionId(session.game_id);
            syncStateVersion(session.state_version, session.legal_actions);
            if (session.pieces && session.pieces.length > 0) {
              const initNorm = normalizePieces(session.pieces);
              setPieces(initNorm);
              if (movesRef.current.length === 0) {
                const initSnaps = [buildInitialSnapshot(initNorm)];
                matchSnapshotsRef.current = initSnaps;
                setMatchSnapshots(initSnaps);
              }
            }
          }
        }
      } catch {
        if (isMounted && resetNonceRef.current === 0) {
          setBackendOnline(false);
        }
      }
    };
    probe();
    return () => {
      isMounted = false;
    };
  }, []);

  // Combat Match Timer - runs while game is IN_PROGRESS on the board tab
  useEffect(() => {
    if (!backendOnline || status !== 'IN_PROGRESS' || activeTab !== 'play') return;
    const interval = setInterval(() => {
      setMatchSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(interval);
  }, [status, activeTab, backendOnline]);

  const formattedTime = useMemo(() => {
    const mins = Math.floor(matchSeconds / 60);
    const secs = matchSeconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  }, [matchSeconds]);

  const selectedPiece = displayedPieces.find((p) => p.piece_id === selectedPieceId) || null;

  // Keyboard navigation for in-game move review (Đầu / Lùi / Tiến / Cuối)
  useEffect(() => {
    if (activeTab !== 'play' || confirmModalType !== null || isGameOverModalOpen) return;
    if (maxSnapshotIndex <= 0) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'TEXTAREA' || tag === 'INPUT' || tag === 'SELECT') return;
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        handleNavigateSnapshot(Math.max(0, effectiveSnapshotIndex - 1));
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        handleNavigateSnapshot(effectiveSnapshotIndex + 1);
      } else if (e.key === 'Home') {
        e.preventDefault();
        handleNavigateSnapshot(0);
      } else if (e.key === 'End') {
        e.preventDefault();
        handleNavigateSnapshot(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    activeTab,
    confirmModalType,
    isGameOverModalOpen,
    maxSnapshotIndex,
    effectiveSnapshotIndex,
  ]);

  // Calculate legal actions for currently selected piece of active side
  const legalActions = useMemo(() => {
    if (status === 'GAME_OVER' || isAiThinking || isReviewingPast || gameMode === 'AI_VS_AI') return [];
    if (!selectedPiece || selectedPiece.side !== sideToMove) return [];
    if (!backendOnline || !gameSessionId || (gameMode === 'HUMAN_VS_AI' && sideToMove !== humanSide)) return [];
    return serverActions.filter((action) =>
      action.piece_id === selectedPiece.piece_id &&
      ((action.action_type !== 'MOVE' && action.action_type !== 'CAPTURE_REPLACE') ||
        (action.carry_cargo ?? true) === carryCargoWithMovement)
    );
  }, [status, isAiThinking, isReviewingPast, gameMode, selectedPiece, sideToMove,
      humanSide, backendOnline, gameSessionId, serverActions, carryCargoWithMovement]);

  const handleSelectPiece = (piece: PieceState) => {
    setCarryCargoWithMovement(true);
    if (isReviewingPast) {
      setSelectedPieceId((prev) => (prev === piece.piece_id ? null : piece.piece_id));
      return;
    }
    if (status === 'GAME_OVER' || isAiThinking) return;
    // Trong chế độ AI đối đầu AI (Khán đài), chỉ chọn quân để quan sát chi tiết
    if (gameMode === 'AI_VS_AI') {
      setSelectedPieceId((prev) => (prev === piece.piece_id ? null : piece.piece_id));
      return;
    }
    // Trong chế độ đấu với AI, người chơi chỉ được chọn quân thuộc phe của mình
    if (gameMode === 'HUMAN_VS_AI' && piece.side !== humanSide) {
      return;
    }

    // QUY TẮC 3: Khi đang trong lượt tác chiến tổ hợp (STACK_ACTIVE), người chơi không thể điều khiển quân ở ngoài tổ hợp đó!
    if (activeCompound) {
      if (!activeCompound.memberIds.includes(piece.piece_id)) {
        return;
      }
      // Không thể chọn quân đã hoàn thành nước đi trong lượt này
      if (activeCompound.movedPieceIds.includes(piece.piece_id)) {
        return;
      }
    }

    // Ở sở chỉ huy thường (chưa phong Anh hùng), sở chỉ huy không thể di chuyển nên nếu có Tư lệnh trong đó,
    // click vào sẽ tự động chọn Tư lệnh để di chuyển ra ngoài!
    if (piece.type === 'HEADQUARTERS' && !piece.is_hero) {
      const carriedCommander = pieces.find(
        (p) => p.is_alive && p.carried_by_id === piece.piece_id && p.type === 'COMMANDER'
      );
      if (carriedCommander) {
        if (activeCompound && activeCompound.movedPieceIds.includes(carriedCommander.piece_id)) {
          return;
        }
        if (selectedPieceId === carriedCommander.piece_id) {
          setSelectedPieceId(null);
        } else {
          setSelectedPieceId(carriedCommander.piece_id);
        }
        return;
      }
    }

    if (selectedPieceId === piece.piece_id) {
      setSelectedPieceId(null);
    } else {
      setSelectedPieceId(piece.piece_id);
    }
  };

  const handleConfirmCompound = async () => {
    if (isReviewingPast) return;
    const currentSide = sideToMove;
    const compoundSnapshot = activeCompound;
    const currentPieces = piecesRef.current;

    setSelectedPieceId(null);
    setCarryCargoWithMovement(true);

    // Đồng bộ kết thúc lượt tổ hợp sang FastAPI backend (nếu online)
    if (backendOnline && gameSessionId) {
      try {
        const gs = await apiClient.endTurn(gameSessionId, stateVersionRef.current);
        if (gameSessionIdRef.current !== gameSessionId) return;
        syncStateVersion(gs.state_version, gs.legal_actions);
        const nextNormalized =
          gs.pieces && gs.pieces.length > 0 ? normalizePieces(gs.pieces) : currentPieces;
        setPieces(nextNormalized);
        const nextCaptured = nextNormalized.filter(p => !p.is_alive);
        setCapturedPieces(nextCaptured);
        const nextScores = gs.scores
          ? { RED: gs.scores.RED, BLUE: gs.scores.BLUE }
          : { ...scoresRef.current };
        if (gs.scores) {
          setScores(nextScores);
        }
        const notation = gs.last_event?.notation || 'CONFIRM_DEPLOYMENT';
        const confirmAction: LegalAction = {
          action_id: `confirm_${Date.now()}`,
          action_type: 'END_TURN',
          piece_id: 'COMPOUND',
          from_pos: compoundSnapshot?.originPos || { x: 0, y: 0 },
          to_pos: compoundSnapshot?.originPos || { x: 0, y: 0 },
          target_piece_id: null,
          notation,
          description:
            lang === 'vi'
              ? 'Đã xác nhận hoàn tất lượt tác chiến của tổ hợp.'
              : 'Compound deployment turn completed.',
        };
        const confirmRecord: MoveRecord = {
          move_number: movesRef.current.length + 1,
          side: currentSide,
          action: confirmAction,
          notation,
          captured_piece_type: null,
          timestamp: Date.now(),
        };
        const nextMoves: MoveRecord[] = [...movesRef.current, confirmRecord];
        setMoves(nextMoves);

        const nextCompound = extractCompoundState(gs, nextNormalized);
        appendMatchSnapshot({
          pieces: nextNormalized,
          scores: nextScores,
          capturedPieces: nextCaptured,
          sideToMove: gs.side_to_move,
          lastMove: confirmRecord,
          activeCompound: nextCompound,
          movesCount: nextMoves.length,
        });

        if (gs.status === 'GAME_OVER') {
          setStatus('GAME_OVER');
          setGameResult(
            buildGameResultFromDTO(gs, nextMoves, matchSeconds, nextScores, currentSide)
          );
          setIsGameOverModalOpen(true);
          return;
        }

        setActiveCompound(nextCompound);
        setSideToMove(gs.side_to_move);
        return;
      } catch (err) {
        console.warn('Backend endTurn failed:', err);
        if (err instanceof ApiError) {
          try {
            const fresh = await apiClient.getGame(gameSessionId);
            if (gameSessionIdRef.current !== gameSessionId) return;
            syncStateVersion(fresh.state_version, fresh.legal_actions);
            const freshNormalized = normalizePieces(fresh.pieces);
            setPieces(freshNormalized);
            setScores({ RED: fresh.scores.RED, BLUE: fresh.scores.BLUE });
            setActiveCompound(extractCompoundState(fresh, freshNormalized));
            setSideToMove(fresh.side_to_move);
            if (fresh.status === 'GAME_OVER') {
              setStatus('GAME_OVER');
              setGameResult(buildGameResultFromDTO(fresh, movesRef.current, matchSeconds, scoresRef.current, currentSide));
              setIsGameOverModalOpen(true);
            }
            return;
          } catch {
            setBackendOnline(false);
          }
        } else {
          setBackendOnline(false);
        }
      }
    }

  };

  const currentAgentId = gameMode === 'AI_VS_AI'
    ? (sideToMove === 'RED' ? redAgentId : blueAgentId)
    : opponentAgentId;

  const triggerAiStep = async () => {
    if (status === 'GAME_OVER' || isAiThinking || isReviewingPast) return;
    setAiDecisionFailed(false);
    setIsAiThinking(true);
    const actingSide = sideToMove;
    const effectiveTimeBudgetMs = gameMode === 'AI_VS_AI' ? aiVsAiTimeBudgetMs : null;

    const sessionIdAtCall = gameSessionIdRef.current;
    const nonceAtCall = resetNonceRef.current;

    try {
      if (backendOnline && sessionIdAtCall) {
        const prevPieces = piecesRef.current;
        const aiRes = await apiClient.aiStep(sessionIdAtCall, effectiveTimeBudgetMs, currentAgentId);
        if (resetNonceRef.current !== nonceAtCall) return;
        syncStateVersion(aiRes.state_version, aiRes.game_state.legal_actions);

        // PHÒNG THỦ TUYỆT ĐỐI: Kiểm tra quân thực hiện nước đi của AI
        if (aiRes.event.actor_id && aiRes.event.actor_id !== 'COMPOUND') {
          const actorPiece = prevPieces.find((p) => p.piece_id === aiRes.event.actor_id);
          if (actorPiece && actorPiece.side !== actingSide) {
            console.error('LỖI AN TOÀN: Backend AI trả về quân không thuộc lượt hiện tại! Đang đồng bộ lại trạng thái...');
            try {
              const fresh = await apiClient.getGame(sessionIdAtCall);
              if (resetNonceRef.current !== nonceAtCall) return;
              syncStateVersion(fresh.state_version, fresh.legal_actions);
              const freshNormalized = normalizePieces(fresh.pieces);
              setPieces(freshNormalized);
              if (fresh.scores) setScores({ RED: fresh.scores.RED, BLUE: fresh.scores.BLUE });
              setActiveCompound(extractCompoundState(fresh, freshNormalized));
              setSideToMove(fresh.side_to_move);
              if (fresh.status === 'GAME_OVER') {
                setStatus('GAME_OVER');
                setGameResult(
                  buildGameResultFromDTO(
                    fresh,
                    movesRef.current,
                    matchSeconds,
                    fresh.scores || scoresRef.current,
                    actingSide
                  )
                );
                setIsGameOverModalOpen(true);
              }
            } catch {
              setBackendOnline(false);
            }
            return;
          }
        }

        const nextNormalized =
          aiRes.game_state.pieces && aiRes.game_state.pieces.length > 0
            ? normalizePieces(aiRes.game_state.pieces)
            : prevPieces;
        const prevDeadIds = new Set(prevPieces.filter((p) => !p.is_alive).map((p) => p.piece_id));
        const newlyDead = nextNormalized.filter((p) => !p.is_alive && !prevDeadIds.has(p.piece_id));
        const nextCaptured =
          newlyDead.length > 0
            ? [...capturedPiecesRef.current, ...newlyDead]
            : capturedPiecesRef.current;
        if (newlyDead.length > 0) {
          setCapturedPieces(nextCaptured);
        }
        setPieces(nextNormalized);

        const nextScores = aiRes.game_state.scores
          ? {
              RED: aiRes.game_state.scores.RED,
              BLUE: aiRes.game_state.scores.BLUE,
            }
          : { ...scoresRef.current };
        if (aiRes.game_state.scores) {
          setScores(nextScores);
        }

        const targetPiece = aiRes.event.target_id
          ? prevPieces.find((p) => p.piece_id === aiRes.event.target_id) || null
          : null;
        const actorBefore = prevPieces.find((p) => p.piece_id === aiRes.event.actor_id);
        const fromPos = aiRes.event.details?.from_pos
          ? { ...aiRes.event.details.from_pos }
          : actorBefore
          ? { ...actorBefore.position }
          : { x: 0, y: 0 };
        const toPos = aiRes.event.details?.to_pos
          ? { ...aiRes.event.details.to_pos }
          : (() => {
              const actorAfter = nextNormalized.find((p) => p.piece_id === aiRes.event.actor_id);
              return actorAfter ? { ...actorAfter.position } : fromPos;
            })();
        const rawActionType = aiRes.event.details?.action_type as ActionType | undefined;
        const resolvedActionType: ActionType =
          rawActionType ||
          (aiRes.event.actor_id === 'COMPOUND'
            ? 'END_TURN'
            : aiRes.event.event_type === 'PIECE_CAPTURED'
            ? 'CAPTURE_REPLACE'
            : 'MOVE');

        const rawTelemetry = (aiRes.event.details?.telemetry as Record<string, any>) || null;
        const newRecord: MoveRecord = {
          move_number: movesRef.current.length + 1,
          side: actingSide,
          agent_id: currentAgentId,
          telemetry: rawTelemetry,
          action: {
            action_id: `ai_${Date.now()}`,
            action_type: resolvedActionType,
            piece_id: aiRes.event.actor_id || '',
            from_pos: fromPos,
            to_pos: toPos,
            target_piece_id: aiRes.event.target_id || null,
            carry_cargo:
              typeof aiRes.event.details?.carry_cargo === 'boolean'
                ? aiRes.event.details.carry_cargo
                : resolvedActionType !== 'CAPTURE_STAND',
            notation: aiRes.event.notation,
            description: `Nước đi của ${getAgentDisplayName(currentAgentId)}`,
          },
          notation: aiRes.event.notation,
          captured_piece_type:
            targetPiece && !nextNormalized.some((p) => p.is_alive && p.piece_id === targetPiece.piece_id)
              ? targetPiece.type
              : null,
          timestamp: Date.now(),
        };
        const nextMoves = [...movesRef.current, newRecord];
        setMoves(nextMoves);

        const nextCompound =
          aiRes.game_state.status === 'GAME_OVER'
            ? null
            : extractCompoundState(aiRes.game_state, nextNormalized);

        appendMatchSnapshot({
          pieces: nextNormalized,
          scores: nextScores,
          capturedPieces: nextCaptured,
          sideToMove: aiRes.game_state.side_to_move,
          lastMove: newRecord,
          activeCompound: nextCompound,
          movesCount: nextMoves.length,
        });

        if (aiRes.game_state.status === 'GAME_OVER') {
          setStatus('GAME_OVER');
          setGameResult(
            buildGameResultFromDTO(
              aiRes.game_state,
              nextMoves,
              matchSeconds,
              nextScores,
              actingSide
            )
          );
          setIsGameOverModalOpen(true);
          setSelectedPieceId(null);
          setActiveCompound(null);
          return;
        }

        setSelectedPieceId(null);
        setActiveCompound(nextCompound);
        setSideToMove(aiRes.game_state.side_to_move);
      }
    } catch (err) {
      if (resetNonceRef.current !== nonceAtCall) return;
      if (err instanceof ApiError && ['AGENT_INTERNAL_ERROR', 'AGENT_NOT_FOUND'].includes(err.code)) {
        setIsAiVsAiPlaying(false);
        setAiDecisionFailed(true);
        return;
      }
      console.error('Lỗi khi thực thi nước đi AI:', err);
      if (err instanceof ApiError && backendOnline && sessionIdAtCall) {
        try {
          const fresh = await apiClient.getGame(sessionIdAtCall);
          if (resetNonceRef.current !== nonceAtCall) return;
          syncStateVersion(fresh.state_version, fresh.legal_actions);
          const freshNormalized = normalizePieces(fresh.pieces);
          setPieces(freshNormalized);
          if (fresh.scores) setScores({ RED: fresh.scores.RED, BLUE: fresh.scores.BLUE });
          setActiveCompound(extractCompoundState(fresh, freshNormalized));
          setSideToMove(fresh.side_to_move);
          if (fresh.status === 'GAME_OVER') {
            setStatus('GAME_OVER');
            setGameResult(
              buildGameResultFromDTO(
                fresh,
                movesRef.current,
                matchSeconds,
                fresh.scores || scoresRef.current,
                actingSide
              )
            );
            setIsGameOverModalOpen(true);
          }
        } catch {
          setBackendOnline(false);
        }
      }
      if (!(err instanceof ApiError)) setBackendOnline(false);
    } finally {
      setIsAiThinking(false);
    }
  };

  // Tự động kích hoạt nước đi của AI khi đến lượt phe của AI trong chế độ HUMAN_VS_AI
  useEffect(() => {
    const isBoardView = activeTab === 'play' || activeTab === 'aiVsAi';
    if (status !== 'IN_PROGRESS' || !isBoardView || isReviewingPast) return;
    if (!backendOnline || !gameSessionId) return;
    const aiSide: Side = humanSide === 'RED' ? 'BLUE' : 'RED';
    if (gameMode === 'HUMAN_VS_AI' && sideToMove === aiSide && !isAiThinking && !aiDecisionFailed) {
      const timer = setTimeout(() => {
        triggerAiStep();
      }, 600);
      return () => clearTimeout(timer);
    }
  }, [
    sideToMove,
    gameMode,
    humanSide,
    status,
    activeTab,
    isAiThinking,
    aiDecisionFailed,
    activeCompound,
    isReviewingPast,
    gameSessionId,
    backendOnline,
  ]);

  // Tự động kích hoạt vòng lặp lượt cờ trong chế độ AI_VS_AI (Khán đài)
  useEffect(() => {
    const isBoardView = activeTab === 'play' || activeTab === 'aiVsAi';
    if (gameMode !== 'AI_VS_AI') return;
    if (status !== 'IN_PROGRESS' || !isBoardView || isReviewingPast) {
      if (isAiVsAiPlaying) setIsAiVsAiPlaying(false);
      return;
    }
    if (!backendOnline || !gameSessionId || !isAiVsAiPlaying || isAiThinking) return;

    const timer = setTimeout(() => {
      triggerAiStep();
    }, aiVsAiSpeedMs);
    return () => clearTimeout(timer);
  }, [
    sideToMove,
    gameMode,
    status,
    activeTab,
    isAiVsAiPlaying,
    isAiThinking,
    activeCompound,
    isReviewingPast,
    aiVsAiSpeedMs,
    gameSessionId, backendOnline,
    moves.length,
  ]);

  const handleExecuteAction = async (action: LegalAction) => {
    if (status === 'GAME_OVER' || isReviewingPast || isAiThinking) return;

    const currentPieces = piecesRef.current;
    const currentSide = sideToMove;
    const effectiveCarryCargo = action.carry_cargo ?? true;
    // 1. Khi kết nối FastAPI backend online: sử dụng trạng thái trả về từ backend làm chuẩn duy nhất
    if (backendOnline && gameSessionId) {
      try {
        const res = await apiClient.executeAction(gameSessionId, {
          action_id: action.action_id,
          action_type: action.action_type,
          piece_id: action.piece_id,
          to_pos: action.to_pos,
          target_piece_id: action.target_piece_id,
          state_version: stateVersionRef.current,
          carry_cargo: effectiveCarryCargo,
        });
        if (gameSessionIdRef.current !== gameSessionId) return;
        syncStateVersion(res.state_version, res.game_state.legal_actions);
        const gs = res.game_state;
        const nextNormalized =
          normalizePieces(gs.pieces);
        const prevDeadIds = new Set(currentPieces.filter((p) => !p.is_alive).map((p) => p.piece_id));
        const newlyDead = nextNormalized.filter((p) => !p.is_alive && !prevDeadIds.has(p.piece_id));
        const nextCaptured =
          newlyDead.length > 0
            ? [...capturedPiecesRef.current, ...newlyDead]
            : capturedPiecesRef.current;
        if (newlyDead.length > 0) {
          setCapturedPieces(nextCaptured);
        }
        setPieces(nextNormalized);

        const nextScores = gs.scores
          ? { RED: gs.scores.RED, BLUE: gs.scores.BLUE }
          : { ...scoresRef.current };
        if (gs.scores) {
          setScores(nextScores);
        }

        const capPiece = action.target_piece_id
          ? currentPieces.find((p) => p.piece_id === action.target_piece_id) || null
          : null;
        const newRecord: MoveRecord = {
          move_number: movesRef.current.length + 1,
          side: currentSide,
          action,
          notation: res.event.notation || action.notation,
          captured_piece_type:
            capPiece && !nextNormalized.some((p) => p.is_alive && p.piece_id === capPiece.piece_id)
              ? capPiece.type
              : null,
          timestamp: Date.now(),
        };
        const nextMoves = [...movesRef.current, newRecord];
        setMoves(nextMoves);
        setCarryCargoWithMovement(true);
        setSelectedPieceId(null);

        const nextCompound =
          gs.status === 'GAME_OVER' ? null : extractCompoundState(gs, nextNormalized);

        appendMatchSnapshot({
          pieces: nextNormalized,
          scores: nextScores,
          capturedPieces: nextCaptured,
          sideToMove: gs.side_to_move,
          lastMove: newRecord,
          activeCompound: nextCompound,
          movesCount: nextMoves.length,
        });

        if (gs.status === 'GAME_OVER') {
          setStatus('GAME_OVER');
          setGameResult(
            buildGameResultFromDTO(gs, nextMoves, matchSeconds, nextScores, currentSide)
          );
          setIsGameOverModalOpen(true);
          setActiveCompound(null);
          return;
        }

        setActiveCompound(nextCompound);
        setSideToMove(gs.side_to_move);
        return;
      } catch (err) {
        console.warn('Backend action synchronization failed:', err);
        if (err instanceof ApiError) {
          try {
            const fresh = await apiClient.getGame(gameSessionId);
            if (gameSessionIdRef.current !== gameSessionId) return;
            syncStateVersion(fresh.state_version, fresh.legal_actions);
            const freshNormalized = normalizePieces(fresh.pieces);
            setPieces(freshNormalized);
            setScores({ RED: fresh.scores.RED, BLUE: fresh.scores.BLUE });
            setActiveCompound(extractCompoundState(fresh, freshNormalized));
            setSideToMove(fresh.side_to_move);
            if (fresh.status === 'GAME_OVER') {
              setStatus('GAME_OVER');
              setGameResult(
                buildGameResultFromDTO(
                  fresh,
                  movesRef.current,
                  matchSeconds,
                  { RED: fresh.scores.RED, BLUE: fresh.scores.BLUE },
                  currentSide
                )
              );
              setIsGameOverModalOpen(true);
            }
            setCarryCargoWithMovement(true);
            setSelectedPieceId(null);
            return;
          } catch {
            setBackendOnline(false);
          }
        } else {
          setBackendOnline(false);
        }
      }
    }

  };

  const reconnect = async () => {
    const id = gameSessionIdRef.current;
    if (!id) return handleResetBoard();
    try {
      const [gs, ready] = await Promise.all([apiClient.getGame(id), getReadyAgentIds()]);
      if (gameSessionIdRef.current !== id) return;
      setReadyAgentIds(ready);
      syncStateVersion(gs.state_version, gs.legal_actions);
      const next = normalizePieces(gs.pieces);
      setPieces(next);
      setScores(gs.scores);
      setCapturedPieces(next.filter(p => !p.is_alive));
      setSideToMove(gs.side_to_move);
      setActiveCompound(extractCompoundState(gs, next));
      setStatus(gs.status);
      if (gs.status === 'GAME_OVER') {
        setGameResult(buildGameResultFromDTO(gs, movesRef.current, matchSeconds, gs.scores, gs.side_to_move));
        setIsGameOverModalOpen(true);
      }
      setBackendOnline(true);
    } catch {
      setBackendOnline(false);
    }
  };

  const handleRequestNewGame = () => {
    if (moves.length === 0 || status === 'GAME_OVER') {
      handleResetBoard();
    } else {
      setConfirmModalType('NEW_GAME');
    }
  };

  const handleResetBoard = async (
    newMode?: GameMode,
    selection: { humanSide?: Side; opponent?: string; red?: string; blue?: string } = {}
  ) => {
    const modeToUse = newMode || gameMode;
    const newHumanSide = selection.humanSide;
    const humanSideToUse = newHumanSide || humanSide;
    const agentToUse = selection.opponent ?? opponentAgentId;
    if (newMode) setGameMode(newMode);
    if (newHumanSide) setHumanSide(newHumanSide);
    if (newMode && newMode !== 'HUMAN_VS_AI') {
      setBoardFlipped(false);
    } else if (newHumanSide) {
      setBoardFlipped(newHumanSide === 'BLUE');
    }
    setIsAiVsAiPlaying(false);
    const freshInitial = getInitialPieces();
    const initSnaps = [buildInitialSnapshot(freshInitial)];
    matchSnapshotsRef.current = initSnaps;
    setMatchSnapshots(initSnaps);
    setReviewIndex(null);
    setPieces(freshInitial);
    setSelectedPieceId(null);
    setActiveCompound(null);
    setCarryCargoWithMovement(true);
    setSideToMove('RED');
    setScores({ RED: 0, BLUE: 0 });
    setMoves([]);
    setCapturedPieces([]);
    setStatus('IN_PROGRESS');
    setGameResult(null);
    setIsGameOverModalOpen(false);
    setConfirmModalType(null);
    setMatchSeconds(0);
    syncStateVersion(1, []);
    setIsAiThinking(false);
    setAiDecisionFailed(false);
    resetNonceRef.current += 1;
    const currentNonce = resetNonceRef.current;

    {
      syncGameSessionId(null);
      try {
        if (readyAgentIds.length === 0) setReadyAgentIds(await getReadyAgentIds());
        const session = await apiClient.createGame({
          mode: modeToUse,
          player_side: modeToUse === 'HUMAN_VS_AI' ? humanSideToUse : 'RED',
          red_agent_id:
            modeToUse === 'AI_VS_AI'
              ? selection.red ?? redAgentId
              : modeToUse === 'HUMAN_VS_AI' && humanSideToUse === 'BLUE'
              ? agentToUse
              : null,
          blue_agent_id:
            modeToUse === 'AI_VS_AI'
              ? selection.blue ?? blueAgentId
              : modeToUse === 'HUMAN_VS_AI' && humanSideToUse === 'RED'
              ? agentToUse
              : null,
        });
        if (resetNonceRef.current !== currentNonce) return;
        setBackendOnline(true);
        syncGameSessionId(session.game_id);
        syncStateVersion(session.state_version, session.legal_actions);
        if (session.pieces && session.pieces.length > 0) {
          const initNorm = normalizePieces(session.pieces);
          const backendSnaps = [buildInitialSnapshot(initNorm)];
          matchSnapshotsRef.current = backendSnaps;
          setMatchSnapshots(backendSnaps);
          setReviewIndex(null);
          setPieces(initNorm);
        }
      } catch (err) {
        if (resetNonceRef.current === currentNonce) setBackendOnline(false);
        console.warn('Backend new game creation failed:', err);
      }
    }
  };

  const handleRequestResign = () => {
    if (status === 'GAME_OVER' || isReviewingPast || isAiThinking) return;
    setConfirmModalType('RESIGN');
  };

  const finishGame = async (kind: 'RESIGN' | 'DRAW') => {
    if (!backendOnline || !gameSessionId) return;
    const side = gameMode === 'HUMAN_VS_AI' ? humanSide : sideToMove;
    try {
      const gs = kind === 'DRAW'
        ? await apiClient.drawGame(gameSessionId, side)
        : await apiClient.resignGame(gameSessionId, side);
      if (gameSessionIdRef.current !== gameSessionId) return;
      syncStateVersion(gs.state_version, gs.legal_actions);
      setStatus(gs.status);
      setGameResult(buildGameResultFromDTO(gs, movesRef.current, matchSeconds, gs.scores, side));
      setReviewIndex(null);
      setConfirmModalType(null);
      setIsGameOverModalOpen(true);
    } catch {
      setBackendOnline(false);
      setConfirmModalType(null);
    }
  };

  const handleRequestDraw = () => {
    if (!backendOnline || !gameSessionId || status === 'GAME_OVER' || isReviewingPast) return;
    setConfirmModalType('DRAW');
  };

  const handleCopyMatchLog = () => {
    if (moves.length === 0) return;
    const resolvedWinner: Side | 'DRAW' =
      gameResult?.winner === 'RED' || gameResult?.winner === 'BLUE' ? gameResult.winner : 'DRAW';
    const isAiMatch = gameMode === 'AI_VS_AI' || moves.some((m) => m.telemetry != null);
    const metaRedName =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'RED'
          ? t.game.youShort
          : getAgentDisplayName(opponentAgentId)
        : getAgentDisplayName(redAgentId);
    const metaBlueName =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'BLUE'
          ? t.game.youShort
          : getAgentDisplayName(opponentAgentId)
        : getAgentDisplayName(blueAgentId);
    const metaRedId =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'RED'
          ? 'HUMAN'
          : opponentAgentId
        : redAgentId;
    const metaBlueId =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'BLUE'
          ? 'HUMAN'
          : opponentAgentId
        : blueAgentId;
    const formatted = isAiMatch
      ? formatMovesAsAiJsonRecord(moves, {
          gameId: gameSessionId || undefined,
          redAgent: metaRedName,
          blueAgent: metaBlueName,
          redConfigId: metaRedId,
          blueConfigId: metaBlueId,
          winner: resolvedWinner,
          reason: gameResult?.reason || (status === 'GAME_OVER' ? 'GAME_OVER' : 'IN_PROGRESS'),
          finalScores: scores,
          durationSec: matchSeconds,
        })
      : formatFullMatchNotation(moves, {
          winner: resolvedWinner,
          reason: gameResult?.reason || (status === 'GAME_OVER' ? 'GAME_OVER' : 'IN_PROGRESS'),
          finalScores: scores,
          durationFormatted: formattedTime,
        });
    navigator.clipboard.writeText(formatted);
    setCopyNotification(t.game.copySuccessToast);
    setTimeout(() => setCopyNotification(null), 3000);
  };

  const handleAnalyzeMatch = () => {
    if (moves.length === 0) return;
    const resolvedWinner: Side | 'DRAW' =
      gameResult?.winner === 'RED' || gameResult?.winner === 'BLUE' ? gameResult.winner : 'DRAW';
    const isAiMatch = gameMode === 'AI_VS_AI' || moves.some((m) => m.telemetry != null);
    const metaRedName =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'RED'
          ? t.game.youShort
          : getAgentDisplayName(opponentAgentId)
        : getAgentDisplayName(redAgentId);
    const metaBlueName =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'BLUE'
          ? t.game.youShort
          : getAgentDisplayName(opponentAgentId)
        : getAgentDisplayName(blueAgentId);
    const metaRedId =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'RED'
          ? 'HUMAN'
          : opponentAgentId
        : redAgentId;
    const metaBlueId =
      gameMode === 'HUMAN_VS_AI'
        ? humanSide === 'BLUE'
          ? 'HUMAN'
          : opponentAgentId
        : blueAgentId;
    const formatted = isAiMatch
      ? formatMovesAsAiJsonRecord(moves, {
          gameId: gameSessionId || undefined,
          redAgent: metaRedName,
          blueAgent: metaBlueName,
          redConfigId: metaRedId,
          blueConfigId: metaBlueId,
          winner: resolvedWinner,
          reason: gameResult?.reason || (status === 'GAME_OVER' ? 'GAME_OVER' : 'IN_PROGRESS'),
          finalScores: scores,
          durationSec: matchSeconds,
        })
      : formatFullMatchNotation(moves, {
          winner: resolvedWinner,
          reason: gameResult?.reason || (status === 'GAME_OVER' ? 'GAME_OVER' : 'IN_PROGRESS'),
          finalScores: scores,
          durationFormatted: formattedTime,
        });
    navigator.clipboard.writeText(formatted);
    setAnalysisPreloadText(formatted);
    setActiveTab('replays');
  };

  const handleNavigate = (tab: string, mode?: GameMode) => {
    if (tab === 'aiVsAi') {
      handleResetBoard('AI_VS_AI');
      setActiveTab('aiVsAi');
      return;
    }
    if (mode) {
      handleResetBoard(mode);
    }
    setActiveTab(tab);
  };

  return (
    <>
      <Header
        currentLang={lang}
        onLanguageChange={setLang}
        activeTab={activeTab}
        onTabChange={(tab) => {
          if (tab === 'aiVsAi') {
            if (gameMode !== 'AI_VS_AI') {
              handleResetBoard('AI_VS_AI');
            }
          }
          setActiveTab(tab);
        }}
      />

      <main className={styles.main}>
        {/* TAB 1: HOME PAGE (CR-003) */}
        {activeTab === 'home' && (
          <Home lang={lang} onNavigate={handleNavigate} />
        )}

        {/* TAB 2: PLAY TACTICAL BOARD (CR-001, CR-004) */}
        {(activeTab === 'play' || activeTab === 'aiVsAi') && (
          <div className={styles.gameLayout}>
            {/* Left Operational Info Panel (Optimized to free vertical space for board) */}
            <aside className={styles.leftPanel}>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ width: '100%', justifyContent: 'flex-start' }}
                onClick={() => setActiveTab('home')}
                title={t.game.backToHome}
              >
                ← {t.game.backToHome}
              </button>

              {/* Mode Info Card */}
              <div className={`tactical-panel ${styles.modePanel}`}>
                <div className={styles.modePanelHeader}>
                  <span className={styles.modePanelLabel}>
                    {lang === 'vi' ? 'Chế độ' : 'Mode'}
                  </span>
                  <span className="badge">Total Force</span>
                </div>
                <div className={styles.modePanelTitle}>
                  {lang === 'vi' ? 'Tổng lực' : 'Total Force'}
                </div>

                {/* Mode Selector Pill Buttons */}
                <div className={styles.modeSelectorGroup}>
                  <button
                    type="button"
                    className={`${styles.modePill} ${gameMode === 'HUMAN_VS_AI' ? styles.modePillActive : ''}`}
                    onClick={() => {
                      if (gameMode !== 'HUMAN_VS_AI') handleResetBoard('HUMAN_VS_AI');
                    }}
                    disabled={isAiThinking}
                    title={t.game.modeHumanVsAi}
                  >
                    🤖 {t.game.modeHumanVsAi}
                  </button>
                  <button
                    type="button"
                    className={`${styles.modePill} ${gameMode === 'HUMAN_VS_HUMAN' ? styles.modePillActive : ''}`}
                    onClick={() => {
                      if (gameMode !== 'HUMAN_VS_HUMAN') handleResetBoard('HUMAN_VS_HUMAN');
                    }}
                    disabled={isAiThinking}
                    title={t.game.modeHumanVsHuman}
                  >
                    ⚔️ {t.game.modeHumanVsHuman}
                  </button>
                  <button
                    type="button"
                    className={`${styles.modePill} ${gameMode === 'AI_VS_AI' ? styles.modePillActive : ''}`}
                    onClick={() => {
                      if (gameMode !== 'AI_VS_AI') {
                        setActiveTab('aiVsAi');
                        handleResetBoard('AI_VS_AI');
                      }
                    }}
                    disabled={isAiThinking}
                    title={t.game.modeAiVsAi}
                  >
                    ◈ {t.game.modeAiVsAi}
                  </button>
                </div>

                {/* Human vs AI: Select Player Side & Opponent Agent */}
                {gameMode === 'HUMAN_VS_AI' && (
                  <div className={styles.agentSelectSection}>
                    <span className={styles.agentSelectLabel}>
                      {t.game.selectPlayerSide}
                    </span>
                    <div className={styles.sideSelectorGroup} role="group" aria-label={t.game.selectPlayerSide}>
                      <button
                        type="button"
                        className={`${styles.sidePill} ${humanSide === 'RED' ? styles.sidePillRedActive : ''}`}
                        onClick={() => {
                          if (humanSide !== 'RED') {
                            handleResetBoard('HUMAN_VS_AI', { humanSide: 'RED' });
                          }
                        }}
                        disabled={isAiThinking}
                      >
                        <span>🔴 {t.game.redSideOption}</span>
                        <span className={styles.sidePillSub}>
                          {lang === 'vi' ? 'Đi trước' : '1st turn'}
                        </span>
                      </button>
                      <button
                        type="button"
                        className={`${styles.sidePill} ${humanSide === 'BLUE' ? styles.sidePillBlueActive : ''}`}
                        onClick={() => {
                          if (humanSide !== 'BLUE') {
                            handleResetBoard('HUMAN_VS_AI', { humanSide: 'BLUE' });
                          }
                        }}
                        disabled={isAiThinking}
                      >
                        <span>🔵 {t.game.blueSideOption}</span>
                        <span className={styles.sidePillSub}>
                          {lang === 'vi' ? 'Đi sau' : '2nd turn'}
                        </span>
                      </button>
                    </div>
                    <div className={styles.sideAiHint}>
                      <span>🤖 {t.game.aiPlaysSideLabel}</span>
                      <strong
                        style={{
                          color: humanSide === 'RED' ? 'var(--team-blue)' : 'var(--team-red)',
                        }}
                      >
                        {humanSide === 'RED' ? t.game.blueSide : t.game.redSide}
                      </strong>
                    </div>

                    <label className={styles.agentSelectLabel} htmlFor="opponent-agent-select">
                      {t.game.selectOpponent}
                    </label>
                    <select
                      id="opponent-agent-select"
                      className={styles.agentSelectInput}
                      value={opponentAgentId}
                      onChange={(e) => {
                        const newAgent = e.target.value;
                        setOpponentAgentId(newAgent);
                        if (moves.length === 0) {
                          handleResetBoard('HUMAN_VS_AI', { opponent: newAgent });
                        }
                      }}
                      disabled={isAiThinking}
                    >
                      {agentOptions.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                    <div style={{ fontSize: '0.72rem', color: 'var(--text-secondary)', marginTop: '0.25rem', display: 'flex', alignItems: 'center', gap: '0.3rem' }}>
                      <span>⏱️</span>
                      <span>{t.game.humanNoTimeLimit}</span>
                    </div>
                  </div>
                )}

                {/* AI vs AI: Select Red Agent and Blue Agent */}
                {gameMode === 'AI_VS_AI' && (
                  <div className={styles.agentSelectSection}>
                    <div className={styles.agentPairRow}>
                      <div className={styles.agentCol}>
                        <label className={styles.agentSelectLabel} style={{ color: 'var(--crimson-primary)' }}>
                          {t.game.redAgentLabel}
                        </label>
                        <select
                          className={styles.agentSelectInput}
                          value={redAgentId}
                          onChange={(e) => {
                            setRedAgentId(e.target.value);
                            if (moves.length === 0) handleResetBoard('AI_VS_AI', { red: e.target.value });
                          }}
                          disabled={isAiThinking || isAiVsAiPlaying}
                        >
                          {agentOptions.map((opt) => (
                            <option key={opt.id} value={opt.id}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className={styles.agentCol}>
                        <label className={styles.agentSelectLabel} style={{ color: 'var(--team-blue)' }}>
                          {t.game.blueAgentLabel}
                        </label>
                        <select
                          className={styles.agentSelectInput}
                          value={blueAgentId}
                          onChange={(e) => {
                            setBlueAgentId(e.target.value);
                            if (moves.length === 0) handleResetBoard('AI_VS_AI', { blue: e.target.value });
                          }}
                          disabled={isAiThinking || isAiVsAiPlaying}
                        >
                          {agentOptions.map((opt) => (
                            <option key={opt.id} value={opt.id}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className={styles.agentCol} style={{ marginTop: '0.2rem' }}>
                        <label className={styles.agentSelectLabel}>
                          ⏱️ {t.game.aiTimeLimitLabel}
                        </label>
                        <select
                          className={styles.agentSelectInput}
                          value={aiVsAiTimeBudgetMs ?? 'unlimited'}
                          onChange={(e) => {
                            const val = e.target.value;
                            setAiVsAiTimeBudgetMs(val === 'unlimited' ? null : parseInt(val, 10));
                          }}
                          disabled={isAiThinking || isAiVsAiPlaying}
                        >
                          <option value="500">0.5s (500 ms)</option>
                          <option value="1000">1.0s (1000 ms - Mặc định)</option>
                          <option value="2000">2.0s (2000 ms)</option>
                          <option value="3000">3.0s (3000 ms)</option>
                          <option value="5000">5.0s (5000 ms)</option>
                          <option value="unlimited">{t.game.aiTimeLimitUnlimited}</option>
                        </select>
                      </div>
                    </div>
                  </div>
                )}

                <div className={styles.modePanelSpecs}>
                  <div className={styles.modePanelRow}>
                    <span>{lang === 'vi' ? 'Quy mô' : 'Grid'}</span>
                    <strong>11 × 12</strong>
                  </div>
                  <div className={styles.modePanelRow}>
                    <span>{lang === 'vi' ? 'Giao điểm' : 'Points'}</span>
                    <strong>132 pts</strong>
                  </div>
                  <div className={styles.modePanelRow}>
                    <span>{lang === 'vi' ? 'Quân lực' : 'Pieces'}</span>
                    <strong>38 ({lang === 'vi' ? '19/phe' : '19/side'})</strong>
                  </div>
                </div>
              </div>

              {/* Action Log / Move History Panel */}
              <MoveHistory
                moves={moves}
                lang={lang}
                activeSnapshotIndex={effectiveSnapshotIndex}
                totalSnapshots={matchSnapshots.length}
                onNavigateSnapshot={handleNavigateSnapshot}
              />

              {/* Rules Guide Quick Link */}
              <button
                type="button"
                className="btn btn-outline-gold"
                style={{ width: '100%', fontSize: '0.8rem', padding: '0.45rem 0.65rem' }}
                onClick={() => setActiveTab('rules')}
              >
                📖 {lang === 'vi' ? 'Cẩm nang luật' : 'Rules Guide'}
              </button>
            </aside>

            {/* Main Tactical Board Area - Full Vertical Space without top bar */}
            <section className={styles.boardSection}>
              {isReviewingPast && (
                <div className={styles.reviewBanner}>
                  <span>⏪ {t.game.reviewingHistoryBanner}</span>
                  <button
                    type="button"
                    className={styles.reopenBtn}
                    onClick={() => handleNavigateSnapshot(null)}
                  >
                    {t.game.returnToLiveBtn} ⏭
                  </button>
                </div>
              )}

              <Board
                pieces={displayedPieces}
                selectedPieceId={selectedPieceId}
                onSelectPiece={handleSelectPiece}
                legalActions={legalActions}
                onExecuteAction={handleExecuteAction}
                lastMove={displayedLastMove}
                activeCompound={displayedActiveCompound}
                flipped={boardFlipped}
                readOnly={isReviewingPast || gameMode === 'AI_VS_AI'}
                lang={lang}
              />

              <CompoundControlBar
                pieces={displayedPieces}
                selectedPieceId={selectedPieceId}
                activeCompound={displayedActiveCompound}
                carryCargo={carryCargoWithMovement}
                canLeaveCargo={serverActions.some(a => a.piece_id === selectedPieceId && a.carry_cargo === false)}
                onToggleCarryCargo={setCarryCargoWithMovement}
                onSelectPiece={handleSelectPiece}
                onConfirmCompound={serverActions.some(a => a.action_type === 'END_TURN') ? handleConfirmCompound : undefined}
                lang={lang}
                readOnly={isReviewingPast || status === 'GAME_OVER' || isAiThinking || gameMode === 'AI_VS_AI'}
              />

              <div className={`tactical-panel ${styles.reviewControlBar}`}>
                <button
                  type="button"
                  className={styles.reviewNavBtn}
                  disabled={effectiveSnapshotIndex <= 0}
                  onClick={() => handleNavigateSnapshot(0)}
                  title="Home"
                >
                  ⏮ {t.game.navFirst}
                </button>
                <button
                  type="button"
                  className={styles.reviewNavBtn}
                  disabled={effectiveSnapshotIndex <= 0}
                  onClick={() => handleNavigateSnapshot(effectiveSnapshotIndex - 1)}
                  title="ArrowLeft"
                >
                  ◀ {t.game.navPrev}
                </button>
                <span className={styles.reviewStepBadge}>
                  {t.game.stepLabel} {effectiveSnapshotIndex} / {maxSnapshotIndex}
                </span>
                <button
                  type="button"
                  className={styles.reviewNavBtn}
                  disabled={effectiveSnapshotIndex >= maxSnapshotIndex}
                  onClick={() => handleNavigateSnapshot(effectiveSnapshotIndex + 1)}
                  title="ArrowRight"
                >
                  {t.game.navNext} ▶
                </button>
                <button
                  type="button"
                  className={styles.reviewNavBtn}
                  disabled={effectiveSnapshotIndex >= maxSnapshotIndex}
                  onClick={() => handleNavigateSnapshot(null)}
                  title="End"
                >
                  {t.game.navLast} ⏭
                </button>
                <button
                  type="button"
                  className={`${styles.reviewNavBtn} ${
                    boardFlipped ? styles.reviewFlipBtnActive : ''
                  }`}
                  onClick={() => setBoardFlipped((prev) => !prev)}
                  title={t.game.flipBoard}
                >
                  🔄 {t.game.flipBoard}
                </button>
              </div>
            </section>

            {/* Right Sidebar Control & Info Panel */}
            <aside className={styles.sidebar}>
              {/* Match Status Card */}
              <div className={`tactical-panel ${styles.statusCard}`}>
                <div className={styles.statusHeader}>
                  <span className={styles.statusTitle}>{t.game.status}</span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                    <div
                      className={backendOnline ? styles.backendBadgeOnline : styles.backendBadgeOffline}
                      title={backendOnline ? `${t.game.backendOnline} (v${stateVersion})` : t.game.backendOffline}
                    >
                      <span>{backendOnline ? '🟢' : '🟡'}</span>
                      <span>{backendOnline ? 'FastAPI' : t.game.backendOffline}</span>
                    </div>
                    {!backendOnline && <button type="button" onClick={reconnect}>{t.game.retryConnection}</button>}
                    <div className={styles.timerDisplay} title={t.game.timer}>
                      <span>⏱️</span>
                      <span>{formattedTime}</span>
                    </div>
                    <span
                      className="badge"
                      style={
                        status === 'GAME_OVER'
                          ? { color: 'var(--gold-primary)', borderColor: 'var(--gold-primary)' }
                          : {}
                      }
                    >
                      {status === 'GAME_OVER' ? t.game.gameOver : t.game.activeSession}
                    </span>
                  </div>
                </div>

                {/* Game Over Banner with Reopen modal button */}
                {status === 'GAME_OVER' && (
                  <div className={styles.gameOverBanner}>
                    <span className={styles.gameOverText}>
                      {gameResult?.winner === 'RED'
                        ? `★ ${t.game.redSide} thắng`
                        : gameResult?.winner === 'BLUE'
                        ? `★ ${t.game.blueSide} thắng`
                        : `🤝 ${t.game.drawMatch}`}
                    </span>
                    <button
                      type="button"
                      className={styles.reopenBtn}
                      onClick={() => setIsGameOverModalOpen(true)}
                    >
                      {t.game.btnReopenModal}
                    </button>
                  </div>
                )}

                {/* Turn Indicator - Neutral dark background with solid faction pip */}
                <div className={styles.turnIndicator}>
                  <div
                    className={`${styles.turnDot} ${
                      displayedSideToMove === 'BLUE' ? styles.turnDotBlue : ''
                    }`}
                  />
                  <span className={styles.turnText}>
                    {t.game.turn}:{' '}
                    <strong
                      className={
                        displayedSideToMove === 'RED'
                          ? styles.turnSideRed
                          : styles.turnSideBlue
                      }
                    >
                      {displayedSideToMove === 'RED'
                        ? gameMode === 'AI_VS_AI'
                          ? `${t.game.redSide} (${getAgentDisplayName(redAgentId)})`
                          : gameMode === 'HUMAN_VS_AI'
                          ? humanSide === 'RED'
                            ? `${t.game.redSide} (${t.game.youShort})`
                            : `${t.game.redSide} — ${t.game.aiBotName} (${getAgentDisplayName(opponentAgentId)})`
                          : t.game.redSide
                        : gameMode === 'AI_VS_AI'
                        ? `${t.game.blueSide} (${getAgentDisplayName(blueAgentId)})`
                        : gameMode === 'HUMAN_VS_AI'
                        ? humanSide === 'BLUE'
                          ? `${t.game.blueSide} (${t.game.youShort})`
                          : `${t.game.blueSide} — ${t.game.aiBotName} (${getAgentDisplayName(opponentAgentId)})`
                        : t.game.blueSide}
                    </strong>
                  </span>
                </div>

                {displayedLastMove?.telemetry?.completed_depth != null && (
                  <div className={styles.modePanelRow}>
                    <span>{t.analysis.completedDepth}</span>
                    <strong>{displayedLastMove.telemetry.completed_depth} / {displayedLastMove.telemetry.depth}</strong>
                  </div>
                )}

                {aiDecisionFailed && status === 'IN_PROGRESS' && !isReviewingPast && (
                  <div className={styles.aiThinkingBanner} role="alert">
                    <span>{t.game.aiDecisionFailed}</span>
                    <button type="button" className="btn btn-secondary" onClick={triggerAiStep}>
                      {t.game.retryAiMove}
                    </button>
                  </div>
                )}

                {/* AI Thinking Indicator Banner */}
                {isAiThinking && (
                  <div className={styles.aiThinkingBanner}>
                    <span className={styles.aiThinkingSpinner}>⚙️</span>
                    <span>{getAgentDisplayName(currentAgentId)} · {t.game.aiThinking}</span>
                  </div>
                )}

                {/* Spectator Matchup Card in AI vs AI */}
                {gameMode === 'AI_VS_AI' && (
                  <div className={styles.spectatorMatchupCard}>
                    <div className={styles.matchupRow}>
                      <span className={styles.matchupAgentRed} title={getAgentDisplayName(redAgentId)}>
                        🔴 {getAgentDisplayName(redAgentId)}
                      </span>
                      {displayedSideToMove === 'RED' && status === 'IN_PROGRESS' && (
                        <span className={styles.matchupActiveBadge}>Lượt đi</span>
                      )}
                    </div>
                    <div className={styles.matchupRow}>
                      <span className={styles.matchupAgentBlue} title={getAgentDisplayName(blueAgentId)}>
                        🔵 {getAgentDisplayName(blueAgentId)}
                      </span>
                      {displayedSideToMove === 'BLUE' && status === 'IN_PROGRESS' && (
                        <span className={styles.matchupActiveBadge}>Lượt đi</span>
                      )}
                    </div>
                    <div className={styles.speedSelectorGroup}>
                      <span>{t.game.speedLabel}</span>
                      <button
                        type="button"
                        className={`${styles.speedBtn} ${aiVsAiSpeedMs === 500 ? styles.speedBtnActive : ''}`}
                        onClick={() => setAiVsAiSpeedMs(500)}
                      >
                        0.5s
                      </button>
                      <button
                        type="button"
                        className={`${styles.speedBtn} ${aiVsAiSpeedMs === 1000 ? styles.speedBtnActive : ''}`}
                        onClick={() => setAiVsAiSpeedMs(1000)}
                      >
                        1.0s
                      </button>
                      <button
                        type="button"
                        className={`${styles.speedBtn} ${aiVsAiSpeedMs === 2000 ? styles.speedBtnActive : ''}`}
                        onClick={() => setAiVsAiSpeedMs(2000)}
                      >
                        2.0s
                      </button>
                    </div>
                  </div>
                )}

                {/* Score Overview - Clean typography, no nested tinted pills */}
                <div className={styles.scoreRow}>
                  <div className={styles.scoreTeam}>
                    <span className={styles.teamLabelRed}>
                      {t.game.redSide}
                      {gameMode === 'HUMAN_VS_AI'
                        ? humanSide === 'RED'
                          ? ` (${t.game.youShort})`
                          : ' (AI)'
                        : ''}
                    </span>
                    <span className={styles.scoreValue}>
                      {displayedScores.RED}
                    </span>
                  </div>
                  <div className={styles.scoreDivider}>vs</div>
                  <div className={styles.scoreTeam}>
                    <span className={styles.teamLabelBlue}>
                      {t.game.blueSide}
                      {gameMode === 'HUMAN_VS_AI'
                        ? humanSide === 'BLUE'
                          ? ` (${t.game.youShort})`
                          : ' (AI)'
                        : ''}
                    </span>
                    <span className={styles.scoreValue}>
                      {displayedScores.BLUE}
                    </span>
                  </div>
                </div>

                {/* Controls */}
                {gameMode === 'AI_VS_AI' ? (
                  <div className={styles.controls} style={{ flexDirection: 'column', gap: '0.4rem' }}>
                    <div style={{ display: 'flex', gap: '0.4rem', width: '100%' }}>
                      <button
                        type="button"
                        className={`btn ${isAiVsAiPlaying ? 'btn-secondary' : 'btn-primary'}`}
                        style={{ flex: 1.2 }}
                        onClick={() => setIsAiVsAiPlaying((prev) => !prev)}
                        disabled={status === 'GAME_OVER'}
                      >
                        {isAiVsAiPlaying ? t.game.btnPauseMatch : t.game.btnStartMatch}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ flex: 1 }}
                        onClick={triggerAiStep}
                        disabled={status === 'GAME_OVER' || isAiThinking || isAiVsAiPlaying || isReviewingPast}
                        title={t.game.btnStepMatch}
                      >
                        {t.game.btnStepMatch}
                      </button>
                    </div>
                    <div style={{ display: 'flex', gap: '0.4rem', width: '100%' }}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ flex: 1 }}
                        onClick={handleRequestNewGame}
                        disabled={isAiThinking}
                      >
                        🔄 {t.game.newGame}
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline-gold"
                        style={{ flex: 1 }}
                        onClick={handleCopyMatchLog}
                        disabled={moves.length === 0}
                        title={t.game.btnCopyLog}
                      >
                        {t.game.btnCopyLog}
                      </button>
                    </div>
                    <button
                      type="button"
                      className="btn btn-primary"
                      style={{ width: '100%', marginTop: '0.15rem' }}
                      onClick={handleAnalyzeMatch}
                      disabled={moves.length === 0}
                      title={t.game.btnAnalyzeMatch}
                    >
                      {t.game.btnAnalyzeMatch}
                    </button>
                  </div>
                ) : (
                  <>
                    <div className={styles.controls}>
                      <button
                        type="button"
                        className="btn btn-primary"
                        style={{ flex: 1 }}
                        onClick={handleRequestNewGame}
                        disabled={isAiThinking}
                      >
                        🔄 {t.game.newGame}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={triggerAiStep}
                        disabled={
                          status === 'GAME_OVER' ||
                          isAiThinking ||
                          isReviewingPast ||
                          (gameMode === 'HUMAN_VS_AI' && sideToMove === humanSide)
                        }
                        title={t.game.aiMoveBtn}
                      >
                        {t.game.aiMoveBtn}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => {
                          setActiveCompound(null);
                          setSelectedPieceId(null);
                          setSideToMove(sideToMove === 'RED' ? 'BLUE' : 'RED');
                        }}
                        disabled={status === 'GAME_OVER' || isAiThinking || isReviewingPast}
                        title="Chuyển lượt thử nghiệm"
                      >
                        {t.game.swapTurn}
                      </button>
                    </div>

                    <div className={styles.controlsSecondary}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={handleRequestResign}
                        disabled={status === 'GAME_OVER' || isReviewingPast}
                        title={t.game.resign}
                      >
                        🏳️ {t.game.resign}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={handleRequestDraw}
                        disabled={status === 'GAME_OVER' || isReviewingPast}
                        title={t.game.drawOffer}
                      >
                        🤝 {t.game.drawOffer}
                      </button>
                    </div>

                    <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.35rem' }}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ flex: 1, fontSize: '0.76rem', padding: '0.35rem' }}
                        onClick={handleCopyMatchLog}
                        disabled={moves.length === 0}
                        title={t.game.btnCopyLog}
                      >
                        📋 {t.game.btnCopyLog}
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline-gold"
                        style={{ flex: 1.2, fontSize: '0.76rem', padding: '0.35rem' }}
                        onClick={handleAnalyzeMatch}
                        disabled={moves.length === 0}
                        title={t.game.btnAnalyzeMatch}
                      >
                        {t.game.btnAnalyzeMatch}
                      </button>
                    </div>
                  </>
                )}

                {/* Copy notification toast */}
                {copyNotification && (
                  <div className={styles.copyToast}>
                    ✓ {copyNotification}
                  </div>
                )}
              </div>

              {/* Tactical Piece Detail Panel */}
              <PieceDetail
                piece={selectedPiece}
                allPieces={displayedPieces}
                onSelectPiece={handleSelectPiece}
                lang={lang}
                movedPieceIds={displayedActiveCompound?.movedPieceIds}
                readOnly={isReviewingPast || status === 'GAME_OVER' || isAiThinking}
              />

              {/* Captured Pieces Tracker */}
              <CapturedPieces capturedPieces={displayedCapturedPieces} lang={lang} />
            </aside>
          </div>
        )}

        {/* TAB 3: RULES & TACTICS GUIDE */}
        {activeTab === 'rules' && (
          <div className={styles.rulesContainer}>
            <div className={styles.rulesHeader}>
              <div>
                <h2 className={styles.rulesTitle}>
                  {lang === 'vi' ? 'Cẩm Nang Luật Chơi Cờ Tư Lệnh' : 'Commander Chess Rules & Tactics'}
                </h2>
                <p style={{ color: 'var(--text-secondary)', fontSize: '0.88rem', marginTop: '0.25rem' }}>
                  {lang === 'vi'
                    ? 'Chuẩn hóa theo đặc tả luật chính thức docs/GAME_RULES.md — Chiến tranh Tổng lực'
                    : 'Standardized according to official specs docs/GAME_RULES.md — Total Force Warfare'}
                </p>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setActiveTab('play')}
              >
                {t.home.btnPlayNow} →
              </button>
            </div>

            <RuleLab lang={lang} />
            <div className={styles.rulesGrid}>
              {/* Card 1: Địa hình & Bàn cờ */}
              <div className={styles.rulesCard}>
                <h3 className={styles.rulesCardTitle}>
                  <span>◈</span>
                  {lang === 'vi' ? '1. Địa hình & Bàn cờ Chiến thuật' : '1. Strategic Terrain & Board'}
                </h3>
                <ul className={styles.rulesList}>
                  <li>
                    {lang === 'vi'
                      ? 'Bàn cờ gồm 11 đường dọc (X: 0..10) và 12 đường ngang (Y: 0..11), tổng cộng 132 giao điểm. Gốc [0 ; 0] ở góc dưới bên trái.'
                      : 'Board features 11 vertical (X: 0..10) and 12 horizontal lines (Y: 0..11), 132 intersections. Origin [0 ; 0] at bottom-left.'}
                  </li>
                  <li>
                    {gameRuleText.sea[lang]}
                  </li>
                  <li>
                    {gameRuleText.river[lang]}
                  </li>
                </ul>
              </div>

              {/* Card 2: Quy tắc Tối thượng — An toàn Tư lệnh, Chiếu hết & Hòa cờ bí */}
              <div className={styles.rulesCard}>
                <h3 className={styles.rulesCardTitle} style={{ color: 'var(--crimson-primary)' }}>
                  <span>⚠️</span>
                  {lang === 'vi' ? '2. An toàn Tư lệnh, Chiếu hết & Hòa cờ bí' : '2. Commander Safety, Checkmate & Stalemate'}
                </h3>
                <ul className={styles.rulesList}>
                  <li>
                    {lang === 'vi'
                      ? 'Mọi nước đi khiến Tư lệnh bị uy hiếp (đối mặt trực tiếp không quân cản, tự bước vào ô bị ăn, hoặc để quân đang ngồi trên phương tiện địch triển khai ăn được) đều bị cấm tuyệt đối.'
                      : 'Every move leaving your Commander threatened (direct facing, moving into attack, pinned blocker leaving, or enemy carried deployment attack) is strictly illegal.'}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Che chở & Cấm đối mặt khi cõng (DEC-021): Chỉ Sở chỉ huy thường che chở Tư lệnh đã trú bên trong khỏi chiếu & đối mặt. Tư lệnh KHÔNG được lên phương tiện nằm trên đường nhìn Tư lệnh địch, và phương tiện cơ động (Xe tăng, Máy bay, Tàu chiến) đang cõng Tư lệnh KHÔNG được dừng lại trên đường nhìn thẳng thông thoáng đối mặt Tư lệnh địch.'
                      : 'Shelter & Transport Facing Ban (DEC-021): Only regular HQ shelters an already-sheltered Commander from check & facing. Commander cannot board a carrier standing on enemy Commander line of sight, and mobile carriers carrying Commander (Tank, Aircraft, Navy) cannot stop on enemy Commander unobstructed facing line.'}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Chiếu hết để thắng (+50đ): Bên đang bị chiếu mà còn 0 nước đi hợp lệ sẽ thua ngay lập tức.'
                      : 'Checkmate to Win (+50 pts): When in check with 0 legal moves, that side loses immediately.'}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Hòa cờ bí (Stalemate): Khi đến lượt một bên có 0 nước đi hợp lệ nhưng Tư lệnh KHÔNG bị chiếu → ván đấu xử HÒA ngay lập tức.'
                      : 'Stalemate Draw: If the active side has 0 legal moves while NOT in check, the match immediately ends in a DRAW.'}
                  </li>
                </ul>
              </div>

              {/* Card 3: Vành đai lửa Phòng không */}
              <div className={styles.rulesCard}>
                <h3 className={styles.rulesCardTitle}>
                  <span>🔥</span>
                  {lang === 'vi' ? '3. Vành đai lửa Phòng không' : '3. Air Defense Umbrellas'}
                </h3>
                <ul className={styles.rulesList}>
                  <li>
                    {lang === 'vi'
                      ? 'Cao xạ (F): Vùng cấm bay 1 đoạn ngang/dọc (4 ô kề). Tên lửa (L): Vùng cấm bay 1–2 đoạn thẳng + 1 đoạn chéo. Hải quân (H): 1 đoạn thẳng.'
                      : 'Anti-Air (F): 1 orthogonal step. Missile (L): 1–2 orthogonal + 1 diagonal steps. Navy (H): 1 orthogonal step.'}
                  </li>
                  <li>
                    {gameRuleText.airDefense[lang]}
                  </li>
                  <li>
                    {gameRuleText.exchange[lang]}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Radar trên bàn cờ: Khi click chọn quân Máy bay trên bàn cờ, toàn bộ vành đai lửa đối phương (🔥) sẽ hiển thị sáng rõ.'
                      : 'Tactical board radar: Clicking an Aircraft highlights the entire enemy air defense envelope (🔥) on the board.'}
                  </li>
                </ul>
              </div>

              {/* Card 4: Hành quân thần tốc & Cõng quân */}
              <div className={styles.rulesCard}>
                <h3 className={styles.rulesCardTitle}>
                  <span>🚛</span>
                  {lang === 'vi' ? '4. Hành quân Thần tốc & Cõng quân' : '4. Mechanized Transport & Stacking'}
                </h3>
                <ul className={styles.rulesList}>
                  <li>
                    {gameRuleText.pairs[lang]}
                  </li>
                  <li>
                    {gameRuleText.ferry[lang]}
                  </li>
                  <li>
                    {gameRuleText.sortie[lang]}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Phương tiện bị tiêu diệt: Toàn bộ quân đang ngồi bên trong bị chết theo và cộng dồn điểm cho đối phương.'
                      : 'Transport destruction: All passengers inside are destroyed along with the transport, granting cumulative score.'}
                  </li>
                </ul>
              </div>

              {/* Card 5: Phong Anh hùng & Huy hiệu Sao Vàng */}
              <div className={styles.rulesCard} style={{ gridColumn: 'span 2' }}>
                <h3 className={styles.rulesCardTitle}>
                  <span style={{ color: 'var(--gold-primary)' }}>★</span>
                  {lang === 'vi' ? '5. Phong Anh hùng & Huy hiệu Sao Vàng Góc Quân' : '5. Hero Promotion & Golden Star Badge'}
                </h3>
                <ul className={styles.rulesList}>
                  <li>
                    {gameRuleText.hero[lang]}
                  </li>
                  <li>
                    {lang === 'vi'
                      ? 'Phong trễ Sở chỉ huy duy nhất: Nếu còn 2 Sở chỉ huy thì CHƯA phong. Khi còn đúng 1 Sở chỉ huy + Tư lệnh đang núp bên trong, Sở chỉ huy CHƯA phong ngay mà buộc Tư lệnh di chuyển rời Sở chỉ huy trước (nước đi duy nhất), ngay khi Tư lệnh bước ra thì Sở chỉ huy lập tức phong Anh hùng!'
                      : 'Delayed Solitary-HQ Promotion: 2 HQs are never promoted. If only 1 HQ + Commander sheltered inside remain, HQ stays unpromoted until Commander exits (its only legal move), promoting the sole HQ to Hero the instant Commander steps out.'}
                  </li>
                  <li>
                    {gameRuleText.heroRange[lang]}
                  </li>
                </ul>
              </div>
            </div>

            {/* Tactical Reference Table: 11 Piece Classes */}
            <h3 className={styles.rulesSectionTitle}>
              <span>⚔</span>
              {lang === 'vi' ? 'Bảng Tra Cứu Tác Chiến 11 Chủng Loại Quân Cờ' : 'Tactical Reference Matrix — 11 Piece Classes'}
            </h3>

            <div className={styles.rulesTableWrapper}>
              <table className={styles.rulesTable}>
                <thead>
                  <tr>
                    <th>{lang === 'vi' ? 'Quân cờ & Ký hiệu' : 'Piece & Notation'}</th>
                    <th>{lang === 'vi' ? 'Tầm di chuyển' : 'Movement Range'}</th>
                    <th>{lang === 'vi' ? 'Tầm ăn quân' : 'Capture Range'}</th>
                    <th>{lang === 'vi' ? 'Mục tiêu tấn công' : 'Valid Targets'}</th>
                    <th>{lang === 'vi' ? 'Tương tác Sông & Biển' : 'River & Sea Rules'}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--gold-primary)' }}>⋆</span>
                      {lang === 'vi' ? 'Tư lệnh (⋆)' : 'Commander (⋆)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc không hạn chế (bị cản)' : 'Orthogonal unlimited (blocked)'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn (thế chỗ @ hoặc _@_)' : 'Orthogonal 1 step (@ or _@_)'}</td>
                    <td>{gameRuleText.cmdTargets[lang]}</td>
                    <td>{lang === 'vi' ? 'Tự qua sông sâu được. Cấm lên phương tiện hay dừng xe/tàu/máy bay cõng trên đường nhìn Tư lệnh địch.' : 'Crosses deep river. Cannot board or halt inside mobile carrier on enemy Commander LOS.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--text-secondary)' }}>S</span>
                      {lang === 'vi' ? 'Sở chỉ huy (S)' : 'Headquarters (S)'}
                    </td>
                    <td>{gameRuleText.hqMove[lang]}</td>
                    <td>{gameRuleText.hqAttack[lang]}</td>
                    <td>{lang === 'vi' ? 'Thường che chắn Tư lệnh. Anh hùng chiến đấu như Bộ binh Anh hùng.' : 'Regular shelters Commander. Hero fights like Hero Infantry.'}</td>
                    <td>{lang === 'vi' ? 'Chỉ Sở chỉ huy duy nhất mới phong Anh hùng (phong trễ nếu Tư lệnh đang núp).' : 'Only sole HQ promotes to Hero (delayed while Commander is inside).'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--crimson-primary)' }}>B</span>
                      {lang === 'vi' ? 'Bộ binh (B)' : 'Infantry (B)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn' : 'Orthogonal 1 step'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn (thế chỗ @)' : 'Orthogonal 1 step (@)'}</td>
                    <td>{lang === 'vi' ? 'Mọi quân mặt đất, Máy bay và tàu ven bờ.' : 'Ground units, Aircraft, and coastal ships.'}</td>
                    <td>{lang === 'vi' ? 'Bơi qua sông sâu được. Lên xe tăng, tàu chiến.' : 'Swims across deep river. Boards tanks, warships.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--crimson-primary)' }}>D</span>
                      {lang === 'vi' ? 'Dân quân (D)' : 'Militia (D)'}
                    </td>
                    <td>{lang === 'vi' ? '8 hướng (ngang/dọc/chéo) 1 đoạn' : 'All 8 directions, 1 step'}</td>
                    <td>{lang === 'vi' ? '8 hướng 1 đoạn (thế chỗ @)' : 'All 8 directions, 1 step (@)'}</td>
                    <td>{lang === 'vi' ? 'Mọi quân mặt đất, Máy bay và tàu ven bờ.' : 'Ground units, Aircraft, and coastal ships.'}</td>
                    <td>{lang === 'vi' ? 'Qua sông sâu được. Không ra biển sâu.' : 'Crosses deep river. Cannot enter deep sea.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--gold-primary)' }}>T</span>
                      {lang === 'vi' ? 'Xe tăng (T)' : 'Tank (T)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1–2 đoạn (bị cản ở đoạn 1)' : 'Orthogonal 1–2 steps (blocked)'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1–2 đoạn (thế chỗ @)' : 'Orthogonal 1–2 steps (@)'}</td>
                    <td>{lang === 'vi' ? 'Quân đất, Máy bay. Bắn tàu biển tại chỗ (_@_).' : 'Ground units, Aircraft. Fires at sea ships in-place (_@_).'}</td>
                    <td>{gameRuleText.tankRiver[lang]}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--text-secondary)' }}>C</span>
                      {lang === 'vi' ? 'Công binh (C)' : 'Engineer (C)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn' : 'Orthogonal 1 step'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn (thế chỗ @)' : 'Orthogonal 1 step (@)'}</td>
                    <td>{lang === 'vi' ? 'Mọi quân mặt đất, Máy bay và tàu ven bờ.' : 'Ground units, Aircraft, and coastal ships.'}</td>
                    <td>{lang === 'vi' ? 'Bơi qua sông sâu. Đứng ở bờ cõng vũ khí nặng qua sông.' : 'Swims river. Bridges/carries heavy weapons across.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--gold-primary)' }}>A</span>
                      {lang === 'vi' ? 'Pháo binh (A)' : 'Artillery (A)'}
                    </td>
                    <td>{lang === 'vi' ? '8 hướng 1–3 đoạn (bị cản)' : 'All 8 directions 1–3 steps (blocked)'}</td>
                    <td>{lang === 'vi' ? '8 hướng 1–3 đoạn (BẮN XUYÊN MỌI QUÂN CẢN)' : 'All 8 directions (PIERCES ALL OBSTACLES)'}</td>
                    <td>{lang === 'vi' ? 'Mọi quân đất, Máy bay. Bắn tàu biển tại chỗ (_@_).' : 'Ground units, Aircraft. Fires at ships in-place (_@_).'}</td>
                    <td>{lang === 'vi' ? 'Không tự qua sông sâu (qua ngầm hoặc Công binh chở).' : 'No deep river alone (needs Engineer or stone ford).'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--team-blue)' }}>F</span>
                      {lang === 'vi' ? 'Cao xạ (F)' : 'Anti-Air (F)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn' : 'Orthogonal 1 step'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1 đoạn (bắn máy bay & bộ binh)' : 'Orthogonal 1 step (hits aircraft & infantry)'}</td>
                    <td>{lang === 'vi' ? 'Bắn hạ máy bay và mọi quân bộ. Tạo vành đai lửa 1 đoạn.' : 'Shoots aircraft and land units. Projects 1-step AA.'}</td>
                    <td>{lang === 'vi' ? 'Không tự qua sông sâu (qua ngầm hoặc Công binh chở).' : 'No deep river alone (except fords or Engineer).'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--team-blue)' }}>L</span>
                      {lang === 'vi' ? 'Tên lửa (L)' : 'Missile (L)'}
                    </td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1–2, chéo 1 đoạn (KHÔNG xuyên cản)' : 'Orthogonal 1–2, diag 1 (blocked on move)'}</td>
                    <td>{lang === 'vi' ? 'Ngang/dọc 1–2, chéo 1 đoạn (ĐƯỢC ĂN XUYÊN CẢN)' : 'Orthogonal 1–2, diag 1 (PIERCES OBSTACLES)'}</td>
                    <td>{lang === 'vi' ? 'Bắn máy bay, tàu chiến, quân đất. Vành đai lửa 2 thẳng + 1 chéo.' : 'Hits aircraft, ships, ground. Projects wide AA umbrella.'}</td>
                    <td>{lang === 'vi' ? 'Di chuyển không xuyên cản, không tự vượt sông sâu (trừ ngầm đá).' : 'Cannot move through blockers; crosses river only via stone fords.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--gold-primary)' }}>K</span>
                      {lang === 'vi' ? 'Máy bay (K)' : 'Aircraft (K)'}
                    </td>
                    <td>{lang === 'vi' ? '8 hướng 1–4 đoạn (BAY XUYÊN MỌI QUÂN)' : 'All 8 directions 1–4 steps (FLIES OVER ALL)'}</td>
                    <td>{lang === 'vi' ? '8 hướng 1–4 đoạn (thế chỗ @ hoặc ném bom _@_)' : 'All 8 directions (@ or bombing _@_)'}</td>
                    <td>{lang === 'vi' ? 'Đánh máy bay (bắt buộc thế chỗ). Đánh đất/biển (ném bom/oanh tạc).' : 'Dogfights aircraft (@). Ground/naval bomb or strike.'}</td>
                    <td>{lang === 'vi' ? 'Bay qua sông, biển, qua đầu quân ta/địch. Bị bắn hạ trong vành đai phòng không.' : 'Flies over river, sea & all pieces. Intercepted by AA umbrellas.'}</td>
                  </tr>
                  <tr>
                    <td className={styles.rulesPieceName}>
                      <span style={{ color: 'var(--team-blue)' }}>H</span>
                      {lang === 'vi' ? 'Hải quân (H)' : 'Navy (H)'}
                    </td>
                    <td>{gameRuleText.navyPass[lang]}</td>
                    <td>{lang === 'vi' ? 'Diệt hạm 4 đoạn, pháo hạm 3 đoạn, cao xạ 1 đoạn (AH: +1)' : 'Ships 4, naval gun into land 3, AA 1 (Hero: +1)'}</td>
                    <td>{lang === 'vi' ? 'Tàu địch, Máy bay (1đ), và bắn Pháo hạm vào đất liền qua vật cản trong 3đ (AH: 4đ).' : 'Enemy ships, Aircraft (1), and bombards inland over obstacles within 3 steps (Hero: 4).'}</td>
                    <td>{lang === 'vi' ? 'Chỉ đi trên Biển (X: 0..2) và Sông (Y: 5..6). Không cắt góc đất liền, tránh 2 ngầm đá.' : 'Operates in Sea (X: 0..2) & River (Y: 5..6), avoiding land corners & stone fords.'}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 4: GAME ANALYSIS RECORD */}
        {activeTab === 'replays' && (
          <GameAnalysisRecord
            lang={lang}
            activeMatchMoves={moves}
            initialText={analysisPreloadText}
          />
        )}

        {/* TAB 5: EXPERIMENT & TOURNAMENT STATISTICS */}
        {activeTab === 'stats' && (
          <Statistics lang={lang} />
        )}

        {/* TAB 6: UNDER DEVELOPMENT MODULES */}
        {activeTab !== 'home' &&
          activeTab !== 'play' &&
          activeTab !== 'aiVsAi' &&
          activeTab !== 'rules' &&
          activeTab !== 'replays' &&
          activeTab !== 'stats' && (
          <div className={styles.devPanel}>
            <div className={styles.devBadge}>⚙</div>
            <h2 className={styles.devTitle}>
              {lang === 'vi' ? 'Chức Năng Đang Phát Triển' : 'Module In Development'}
            </h2>
            <p className={styles.devDesc}>
              {lang === 'vi'
                ? `Chức năng "${t.nav[activeTab as keyof typeof t.nav] || activeTab}" được lên lịch triển khai trong các Task tiếp theo (Task 1.2+) theo lộ trình phát triển của dự án.`
                : `The "${t.nav[activeTab as keyof typeof t.nav] || activeTab}" module is scheduled for implementation in Task 1.2+ according to the project roadmap.`}
            </p>
            <div style={{ display: 'flex', gap: '0.75rem' }}>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setActiveTab('play')}
              >
                {t.home.btnPlayNow}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setActiveTab('home')}
              >
                {t.game.backToHome}
              </button>
            </div>
          </div>
        )}
      </main>

      {/* Confirmation Modal */}
      <ConfirmModal
        isOpen={confirmModalType !== null}
        title={
          confirmModalType === 'NEW_GAME'
            ? t.game.confirmNewGameTitle
            : confirmModalType === 'RESIGN'
            ? t.game.confirmResignTitle
            : t.game.confirmDrawTitle
        }
        description={
          confirmModalType === 'NEW_GAME'
            ? t.game.confirmNewGameDesc
            : confirmModalType === 'RESIGN'
            ? t.game.confirmResignDesc
            : t.game.confirmDrawDesc
        }
        confirmLabel={
          confirmModalType === 'RESIGN'
            ? t.game.resign
            : confirmModalType === 'DRAW'
            ? t.game.drawOffer
            : t.game.newGame
        }
        isDanger={confirmModalType === 'RESIGN' || confirmModalType === 'NEW_GAME'}
        onConfirm={() => {
          if (confirmModalType === 'NEW_GAME') {
            handleResetBoard();
          } else if (confirmModalType === 'RESIGN') {
            finishGame('RESIGN');
          } else if (confirmModalType === 'DRAW') {
            finishGame('DRAW');
          }
        }}
        onCancel={() => setConfirmModalType(null)}
        lang={lang}
      />

      {/* Game Over Victory / Summary Modal */}
      <GameOverModal
        isOpen={isGameOverModalOpen}
        result={gameResult}
        moves={moves}
        lang={lang}
        onNewGame={() => handleResetBoard()}
        onClose={() => setIsGameOverModalOpen(false)}
        onAnalyzeMatch={handleAnalyzeMatch}
      />

      <footer className={styles.footer}>
        <p>
          Commander Chess AI Platform — Saigon University (2026) | Advanced Artificial Intelligence
        </p>
      </footer>
    </>
  );
};


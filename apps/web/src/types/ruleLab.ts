import type { LegalAction, PieceState, PieceType, Side } from './index';

export interface RuleScenario {
  id: string;
  title: { vi: string; en: string };
  piece_type: PieceType;
}

export interface RuleCatalogue {
  engine_version: string;
  scenarios: RuleScenario[];
}

export interface RuleAction extends LegalAction {
  operation: string;
}

export interface RuleSession {
  session_id: string;
  state_version: number;
  side_to_move: Side;
  turn_index: number;
  pieces: PieceState[];
  legal_actions: RuleAction[];
  probe: RuleAction | null;
  expected: {
    accepted: boolean;
    code: string | null;
    terminal: string | null;
    event: string | null;
  } | null;
  terminal: string | null;
  winner: Side | null;
}

export interface RuleVerdict {
  accepted: boolean;
  code: string;
  reason: string;
  generated: boolean;
  matches: boolean | null;
  terminal: string | null;
  events: string[];
  removed: PieceState[];
}

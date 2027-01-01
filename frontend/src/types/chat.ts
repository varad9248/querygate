import type { AnySDUIPayload, CitationItem } from "./sdui";

export interface ChatTurn {
  id: string;
  question: string;
  steps: string[];
  stepsOpen: boolean;
  answer: string;
  streaming: boolean;
  citations: CitationItem[];
  expandedCitationId: string | null;
  components: AnySDUIPayload[];
}

/**
 * The conversation with everything it is drawn with, for a page that fetches it
 * the first time somebody asks (`await import('./ki_conversation/styled')`).
 * `/ki/`, which is a conversation from the start, has the styles in its markup.
 */

import '../../styles/compact-cards.css';
import '../../styles/ki-batch-and-context.css';
import '../../styles/ki-batch-dialogs.css';
import '../../styles/inline-invoice-card.css';
import '../../styles/ki-action-cards.css';
import '../../styles/ki-conversation.css';

export { mountConversation } from './conversation';

import { Link } from '@tanstack/react-router';
import type { GuideCard } from '../../core/guideCard';
import { edhrecCardUrl, tcgplayerSearch } from '../../core/surf';
import { Button } from '../Button';
import { EdhrecMark, ExploreMark, ScryfallMark, TcgplayerMark, TurnOverMark } from '../icons/marks';
import { OutLink, VIEW_ON } from '../OutLink';
import { EarmarkButton } from './EarmarkButton';
import { shortName, type Part } from './parts';

/** A link's cell in the two-column grid; tighter on phones, where the column is narrow. */
const CELL = 'min-w-0 max-sm:gap-1 max-sm:px-1 max-sm:text-xs max-sm:[&>svg]:size-icon-sm';

/** Everything you can do with the card: turn it over, earmark it, and view it elsewhere. */
export function InspectorActions({ card, parts, turnTo, onTurn, onLeave }: {
  card: GuideCard;
  parts: Part[] | null;
  /** The other face's name, when there is one. */
  turnTo: string | null;
  onTurn: () => void;
  onLeave: () => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      {!parts && (
        <div className="flex items-start gap-2">
          {turnTo && (
            <Button tone="paper" title={`Turn over · ${turnTo}`} onClick={onTurn} className="min-w-0 flex-1 max-sm:gap-1 max-sm:px-1 max-sm:text-xs">
              <TurnOverMark className="size-icon-sm shrink-0" />
              Turn over<span className="sr-only"> · {turnTo}</span>
            </Button>
          )}
          <EarmarkButton key={card.name} card={card} />
        </div>
      )}
      {/* Every link here is a "view on": this app's Explorer, then the other sites. */}
      <nav aria-label="View on" className="grid grid-cols-2 gap-1">
        <Link to="/explore" search={{ a: card.name.split(' // ')[0] } as never} onClick={onLeave} title="Open in Explorer" className={`${VIEW_ON} ${CELL}`}>
          <ExploreMark className="size-icon-md shrink-0" />
          Explorer
        </Link>
        {card.href && <OutLink href={card.href} label="Scryfall" Mark={ScryfallMark} className={CELL} />}
        {parts
          ? parts.map((p) => <OutLink key={p.name} href={edhrecCardUrl(p.name)} label="EDHREC" who={shortName(p.name)} Mark={EdhrecMark} compact className={CELL} />)
          : <OutLink href={edhrecCardUrl(card.name)} label="EDHREC" Mark={EdhrecMark} className={CELL} />}
        {parts
          ? parts.map((p) => <OutLink key={p.name} href={tcgplayerSearch(p.name)} label="TCGplayer" who={shortName(p.name)} Mark={TcgplayerMark} compact className={CELL} />)
          : <OutLink href={tcgplayerSearch(card.name)} label="TCGplayer" Mark={TcgplayerMark} className={CELL} />}
      </nav>
    </div>
  );
}

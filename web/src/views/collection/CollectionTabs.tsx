import { lastSearch, useLastSearches } from '../../app/lastSearch';
import { SectionTabs, type SectionTab } from '../../components/SectionTabs';

/** Collection's modes, in the sub-nav strip: the cards you own, and where they came from
 *  (History — ledger entries and store orders in one list). */
export function CollectionTabs() {
  useLastSearches();
  const tabs: SectionTab[] = [
    { id: 'cards', label: 'Cards', link: { to: '/collection', search: lastSearch('/collection') as never, activeOptions: { exact: true, includeSearch: false } } },
    { id: 'history', label: 'History', link: { to: '/collection/history', search: lastSearch('/collection/history') as never, activeOptions: { includeSearch: false } } },
  ];
  return <SectionTabs label="Collection views" tabs={tabs} />;
}

import { PagePlaceholder } from '../components/PagePlaceholder'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function LibraryPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.library} blueprint={BLUEPRINTS.library} />
}

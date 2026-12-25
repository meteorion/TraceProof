import { PagePlaceholder } from '../components/PagePlaceholder'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function SourcesPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.sources} blueprint={BLUEPRINTS.sources} />
}

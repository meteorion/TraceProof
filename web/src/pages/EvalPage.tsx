import { PagePlaceholder } from '../components/PagePlaceholder'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function EvalPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.eval} blueprint={BLUEPRINTS.eval} />
}

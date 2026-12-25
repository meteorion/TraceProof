import { PagePlaceholder } from '../components/PagePlaceholder'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function WorkbenchPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.workbench} blueprint={BLUEPRINTS.workbench} />
}

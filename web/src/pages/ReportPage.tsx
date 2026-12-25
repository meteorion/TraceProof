import { PagePlaceholder } from '../components/PagePlaceholder'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function ReportPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.report} blueprint={BLUEPRINTS.report} />
}

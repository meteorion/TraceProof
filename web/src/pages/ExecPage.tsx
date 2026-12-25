import { PagePlaceholder } from '../components/PagePlaceholder'
import { SseProbe } from '../components/SseProbe'
import { ROUTE_BY_ID } from '../router/routes'
import { BLUEPRINTS } from './blueprints'

export function ExecPage() {
  return <PagePlaceholder meta={ROUTE_BY_ID.exec} blueprint={BLUEPRINTS.exec} extra={<SseProbe />} />
}

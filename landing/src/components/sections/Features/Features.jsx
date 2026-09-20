import FeatureTabs from './FeatureTabs/FeatureTabs.jsx';
import './Features.css';

export default function Features() {
  return (
    <section className="features" id="features">
      <div className="features__motion-bg" aria-hidden="true">
        <span className="features__beam features__beam--one" />
        <span className="features__beam features__beam--two" />
        {/* <span className="features__beam features__beam--three" />
        <span className="features__beam features__beam--four" /> */}
      </div>
      <div className="section-shell">
        <div className='section-header glass-panel'>
          <span className="eyebrow">Развитие сервиса</span>
          <h2 className="section-title">Каждый лист отвечает за конкретное решение</h2>
          <p className="section-lead">
            Примеры расширенной версии на демонстрационных данных. Часть функций ещё разрабатывается; доступный сейчас состав отчётов уточняйте при подключении.
          </p>
        </div>

        <FeatureTabs />
      </div>
    </section>
  );
}

/** A Bengaluru city bus and the domes of Vidhana Soudha. */
export function BusScene() {
  return (
    <svg className="mt-auto -mx-[5vw] hidden w-[calc(100%+10vw)] lg:block" viewBox="0 0 720 375" aria-hidden>
      <defs>
        <linearGradient id="bodywork" x2="0" y2="1">
          <stop stopColor="#fcfdff" /><stop offset="1" stopColor="#a7c9ee" />
        </linearGradient>
        <linearGradient id="windows" x2="0.4" y2="1">
          <stop stopColor="#132645" /><stop offset="1" stopColor="#324e80" />
        </linearGradient>
        <g id="wheel">
          <circle r="29" fill="#09132a"/><circle r="18" fill="#758bb9"/><circle r="13" fill="#becdec"/><circle r="7" fill="#364768"/>
        </g>
        <g id="tree"><path d="M0 0v-50" stroke="#172957" strokeWidth="6"/><circle cy="-58" r="31" fill="#235570"/><circle cx="-16" cy="-50" r="21" fill="#286680"/></g>
        <g id="dome" fill="#526da9">
          <path d="M-28 0v-6h4v-8h3q1-17 21-24 20 7 21 24h3v8h4v6Z"/>
          <path d="M0-36v-13" stroke="#526da9" strokeWidth="3"/><circle cy="-49" r="3"/>
        </g>
      </defs>
      <circle cx="501" cy="137" r="116" fill="#86d9ff" opacity=".09"/>
      <circle cx="501" cy="137" r="94" fill="#86d9ff" opacity=".08"/>
      <path fill="#314781" d="M0 207v-58h35v-35h39v95h24V80h33V65h31v122h24v-48h52v69h48V99h46v82h52v-61h41v87h128v-69h56v-37h31v106h17V71h41v70h22v140H0Z"/>
      <g stroke="#728dd1" strokeWidth="4" strokeDasharray="5 8" opacity=".5">
        {[108, 120, 132, 144, 667, 678, 689].map(x => <path key={x} d={`M${x} 89v123`}/>)}
      </g>
      <g transform="translate(501 99)">
        <use href="#dome" transform="scale(1.38)"/><use href="#dome" x="-98" y="24"/><use href="#dome" x="98" y="24"/>
        <path fill="#526da9" d="M-141 143V46h14V23h62v23h21V0h88v46h21V23h62v23h14v97Z"/>
        <path stroke="#334c8b" strokeWidth="9" strokeDasharray="8 7" d="M-126 61h255M-126 89h255M-31 15h65"/>
        <path stroke="#8ba1d7" strokeWidth="3" d="M-146 44h292M-48 0h96M-134 24h72m124 0h72"/>
      </g>
      <path fill="#203768" d="M0 253q60-89 140-17t208 5 140 0 232-13v147H0Z"/>
      <use href="#tree" x="62" y="256"/><use href="#tree" x="642" y="246"/><use href="#tree" x="702" y="266"/>
      <path d="M0 280h720v95H0Z" fill="#101e3f"/>
      <path d="M0 280h720" stroke="#526a9a" strokeWidth="5"/>
      <path d="M-20 347h780" stroke="#869bc7" strokeDasharray="77 37" strokeWidth="4" opacity=".45"/>
      <ellipse cx="345" cy="311" rx="253" ry="13" fill="#070f25" opacity=".72"/>
      <g transform="translate(114 120)">
        <path d="M12 178V26Q12 5 36 5h374q24 0 31 18l20 65v79q0 12-16 12Z" fill="url(#bodywork)"/>
        <path d="M14 29h410q12 0 15 11l20 56H14Z" fill="url(#windows)"/>
        <path d="M14 101h447v41H14Z" fill="#27cbbb"/>
        <path d="M14 142h447v15H14Z" fill="#2d68c3"/>
        <path d="M14 96h353m-353-68h397" stroke="#8aaed7" strokeWidth="4"/>
        {[28,82,136,249,303].map(x => <g key={x}>
          <rect x={x} y="36" width="47" height="52" rx="3" fill="#4c6c94"/>
          <path d={`M${x} 88l27-52h14l-27 52`} fill="#6280a7"/>
          <path d={`M${x} 53h47`} stroke="#172b50" strokeWidth="3"/>
        </g>)}
        {[190,357].map(x => <g key={x}>
          <rect x={x} y="34" width="52" height="143" rx="4" fill="#0f2140"/>
          {[5,28].map(dx=><rect key={dx} x={x+dx} y="41" width="19" height="121" rx="2" fill="#38537b"/>)}
        </g>)}
        <path d="M416 37h18l19 55h-37Z" fill="#73a3ba"/>
        <rect x="412" y="103" width="49" height="25" fill="#173461"/>
        <path d="M12 166h448" stroke="#152948" strokeWidth="7"/>
        <rect x="24" y="110" width="61" height="23" rx="4" fill="#14233e"/>
        <text x="54" y="127" textAnchor="middle" fill="#ffcd70" fontSize="16" fontWeight="bold">500-D</text>
        <text x="294" y="129" textAnchor="middle" fill="#062f49" fontSize="20" fontWeight="bold" letterSpacing="3">BMTC</text>
        <path stroke="#152949" strokeWidth="6" fill="none" d="M435 42h31v21"/><rect x="461" y="50" width="11" height="25" rx="5" fill="#09152e"/>
        <rect x="437" y="135" width="24" height="10" rx="4" fill="#fff5c6"/><rect x="12" y="143" width="9" height="14" rx="3" fill="#fc7971"/>
        <use href="#wheel" x="117" y="167"/><use href="#wheel" x="312" y="167"/>
      </g>
    </svg>
  );
}

// KTU 2024 Computer Science and Engineering (Group A).
// Programme elective options come from the university syllabus. College offerings
// depend on the student's college and batch, which the current profile does not record.
const scienceRotation = ["GAPHT121 / GXCYT122", "Physics or Chemistry for Information Science", [
    ["GAPHT121", "Physics for Information Science"], ["GXCYT122", "Chemistry for Information Science"],
]];
const wellnessRotation = ["UCHWT127 / UCHUT128", "Health and Wellness or Life Skills and Professional Communication", [
    ["UCHWT127", "Health and Wellness"], ["UCHUT128", "Life Skills and Professional Communication"],
]];
const economicsRotation = ["UCHUT346 / UCHUT347", "Economics for Engineers or Engineering Ethics and Sustainable Development", [
    ["UCHUT346", "Economics for Engineers"], ["UCHUT347", "Engineering Ethics and Sustainable Development"],
]];

const profileCurriculum = {
    1: {
        required: [
            ["GAMAT101", "Mathematics for Information Science 1"],
            scienceRotation,
            ["GMEST103", "Engineering Graphics and Computer Aided Drawing"],
            ["GXEST104", "Introduction to Electrical and Electronics Engineering"],
            ["UCEST105", "Algorithmic Thinking with Python"],
            ["GXESL106", "Basic Electrical and Electronics Engineering Workshop"],
            wellnessRotation,
            ["UCSEM129", "Digital 101 (NASSCOM)"],
        ],
        note: "Check your college’s S1/S2 rotation for shared courses. Digital 101 can be taken in either semester.",
    },
    2: {
        required: [
            ["GAMAT201", "Mathematics for Information Science 2"],
            scienceRotation,
            ["GXEST203", "Foundations of Computing: From Hardware Essentials to Web Design"],
            ["GXEST204", "Programming in C"],
            ["PCCST205", "Discrete Mathematics"],
            ["UCEST206", "Engineering Entrepreneurship and IPR"],
            wellnessRotation,
            ["GXESL208", "IT Workshop"],
            ["UCSEM129", "Digital 101 (NASSCOM)"],
        ],
        note: "Check your college’s S1/S2 rotation for shared courses. Digital 101 can be taken in either semester.",
    },
    3: {
        required: [
            ["GAMAT301", "Mathematics for Computer and Information Science 3"],
            ["PCCST302", "Theory of Computation"],
            ["PCCST303", "Data Structures and Algorithms"],
            ["PBCST304", "Object Oriented Programming"],
            ["GAEST305", "Digital Electronics and Logic Design"],
            economicsRotation,
            ["PCCSL307", "Data Structures Lab"],
            ["PCCSL308", "Digital Lab"],
        ],
        note: "Your college assigns the order of Economics and Engineering Ethics across S3 and S4.",
    },
    4: {
        required: [
            ["GAMAT401", "Mathematics for Computer and Information Science 4"],
            ["PCCST402", "Database Management Systems"],
            ["PCCST403", "Operating Systems"],
            ["PBCST404", "Computer Organization and Architecture"],
            economicsRotation,
            ["PCCSL407", "Operating Systems Lab"],
            ["PCCSL408", "DBMS Lab"],
        ],
        note: "Your college assigns the order of Economics and Engineering Ethics across S3 and S4.",
        slots: ["PE-1"],
    },
    5: {
        required: [
            ["PCCST501", "Computer Networks"],
            ["PCCST502", "Design and Analysis of Algorithms"],
            ["PCCST503", "Machine Learning"],
            ["PBCST504", "Microcontrollers"],
            ["UCHUM506", "Constitution of India (MOOC)"],
            ["PCCSL507", "Networks Lab"],
            ["PCCSL508", "Machine Learning Lab"],
        ],
        slots: ["PE-2"],
    },
    6: {
        required: [
            ["PCCST601", "Compiler Design"],
            ["PCCST602", "Advanced Computing Systems"],
            ["PBCST604", "Fundamentals of Cyber Security"],
            ["GAEST605", "Design Thinking and Product Development"],
            ["PCCSL607", "Systems Lab"],
            ["PCCSP608", "Mini Project"],
        ],
        slots: ["PE-3", "OE/ILE-1"],
    },
    7: {
        required: [
            ["PCCSS705", "Seminar"],
            ["PCCSP706 / PCCSI706", "Major Project or Internship", [
                ["PCCSP706", "Major Project"], ["PCCSI706", "Internship"],
            ]],
        ],
        slots: ["PE-4", "PE-5", "OE/ILE-2", "UE"],
    },
    8: {
        required: [
            ["UEHUT803 / UEHUM803", "Organizational Behavior and Business Communication"],
            ["PCCSP806 / PCCSI806 / PCCSJ806", "Major Project, Internship, or Major Project Phase II", [
                ["PCCSP806", "Major Project"], ["PCCSI806", "Internship"], ["PCCSJ806", "Major Project Phase II"],
            ]],
        ],
        slots: ["PE-6", "OE/ILE-3"],
    },
};

// Cross-department eligibility requires a college offering list, so only PE
// catalog suggestions are included here.
const programmeElectiveCatalog = {
    "PE-1": [
        ["PECST411", "Software Engineering"],
        ["PECST412", "Pattern Recognition"],
        ["PECST413", "Functional Programming"],
        ["PECST414", "Coding Theory"],
        ["PECST415", "VLSI Design"],
        ["PECST416", "Signals and Systems"],
        ["PECST417", "Soft Computing"],
        ["PECST418", "Computational Geometry"],
        ["PECST419", "Cyber Ethics, Privacy and Legal Issues"],
        ["PECST495", "Advanced Data Structures"],
    ],
    "PE-2": [
        ["PECST521", "Software Project Management"],
        ["PECST522", "Artificial Intelligence"],
        ["PECST523", "Data Analytics"],
        ["PECST524", "Data Compression"],
        ["PECST525", "Data Mining"],
        ["PECST526", "Digital Signal Processing"],
        ["PECST527", "Computer Graphics and Multimedia"],
        ["PECST528", "Advanced Computer Architecture"],
        ["PECST595", "Advanced Graph Algorithms"],
    ],
    "PE-3": [
        ["PECST631", "Software Testing"],
        ["PECST632", "Deep Learning"],
        ["PECST633", "Wireless and Mobile Computing"],
        ["PECST634", "Advanced Database Systems"],
        ["PECST635", "Cloud Computing"],
        ["PECST636", "Digital Image Processing"],
        ["PECST637", "Fundamentals of Cryptography"],
        ["PECST638", "Quantum Computing"],
        ["PECST639", "Randomized Algorithms"],
        ["PECST695", "Mobile Application Development"],
    ],
    "PE-4": [
        ["PECST741", "Formal Methods in Software Engineering"],
        ["PECST742", "Web Programming"],
        ["PECST743", "Bioinformatics"],
        ["PECST744", "Information Security"],
        ["PECST745", "Computer Vision"],
        ["PECST746", "Embedded Systems"],
        ["PECST747", "Blockchain and Cryptocurrencies"],
        ["PECST748", "Real Time Systems"],
        ["PECST749", "Approximation Algorithms"],
        ["PECST795", "Topics in Theoretical Computer Science"],
    ],
    "PE-5": [
        ["PECST751", "Advanced Computer Networks"],
        ["PECST752", "Responsible Artificial Intelligence"],
        ["PECST753", "Fuzzy Systems"],
        ["PECST754", "Digital Forensics"],
        ["PECST755", "Internet of Things"],
        ["PECST756", "Game Theory and Mechanism Design"],
        ["PECST757", "High Performance Computing"],
        ["PECST758", "Programming Languages"],
        ["PECST759", "Parallel Algorithms"],
        ["PECST785", "Algorithms for Data Science"],
    ],
    "PE-6": [
        ["PECST861", "Software Architectures"],
        ["PECST862", "Natural Language Processing"],
        ["PECST863", "Topics in Security"],
        ["PECST864", "Computational Complexity"],
        ["PECST865", "Next Generation Interaction Design"],
        ["PECST866", "Speech and Audio Processing"],
        ["PECST867", "Storage Systems"],
        ["PECST868", "Prompt Engineering"],
        ["PECST869", "Computational Number Theory"],
    ],
};
